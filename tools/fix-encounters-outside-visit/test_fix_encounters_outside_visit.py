#!/usr/bin/env python3
"""Tests: python3 -m unittest test_fix_encounters_outside_visit (in this folder). Made-up uuids and dates only."""
import contextlib
import csv
import io
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fix_encounters_outside_visit as fix

ADM = 'yes'


def row(encounter, at, visit='v1', start='2026-08-03T08:00:00.000-0400', stop='2026-08-03T12:00:00.000-0400',
        admission='no', patient='p1', reason='after stop'):
    return {'patient': patient, 'encounter': encounter, 'encounterType': 'et', 'encounterDatetime': at,
            'reason': reason, 'visit': visit, 'visitType': 'vt', 'visitLocation': 'loc', 'visitStart': start,
            'visitStop': stop, 'visitDateChanged': '', 'visitHasAdmission': admission}


def server_visit(uuid, start, stop, patient='p1', voided=False):
    return {'uuid': uuid, 'startDatetime': start, 'stopDatetime': stop, 'voided': voided,
            'patient': {'uuid': patient}, 'visitType': {'uuid': 'vt'}, 'location': {'uuid': 'loc'}}


def server_encounter(uuid, at, visit=None, patient='p1', voided=False):
    return {'uuid': uuid, 'encounterDatetime': at, 'voided': voided, 'patient': {'uuid': patient},
            'visit': {'uuid': visit} if visit else None}


def state_for(rows, visits, encounters=None):
    """A state as load_state builds it, from server-shaped visits and encounters."""
    encounters = encounters or [server_encounter(r['encounter'], r['encounterDatetime']) for r in rows]
    by_uuid = {v['uuid']: fix.to_visit(v) for v in visits}
    return {'encounters': {e['uuid']: fix.to_encounter(e) for e in encounters},
            'visits': {r['visit']: by_uuid.get(r['visit']) for r in rows},
            'patientVisits': {p: [fix.to_visit(v) for v in visits if v['patient']['uuid'] == p and not v['voided']]
                              for p in {r['patient'] for r in rows}}}


def actions(groups):
    return [(e['row']['encounter'], e['action'], e['targetKind'], e['note']) for g in groups for e in g['encounters']]


V1 = server_visit('v1', '2026-08-03T08:00:00.000-0400', '2026-08-03T12:00:00.000-0400')


class PlanTest(unittest.TestCase):

    def test_hospital_stay_is_widened_both_ways(self):
        rows = [row('e1', '2026-08-02T20:00:00.000-0400', admission=ADM, reason='before start'),
                row('e2', '2026-08-06T09:00:00.000-0400', admission=ADM)]
        [g] = fix.plan(rows, state_for(rows, [V1]))
        self.assertEqual(g['widen'], {'start': fix.parse_dt('2026-08-02T20:00:00'),
                                      'stop': fix.parse_dt('2026-08-06T09:00:00'), 'needed': True})
        self.assertEqual(g['create'], [])
        self.assertEqual(actions([g]), [('e1', 'link', 'original visit', ''), ('e2', 'link', 'original visit', '')])

    def test_clinic_later_days_get_a_visit_each_first_to_last_encounter(self):
        rows = [row('e1', '2026-08-05T09:10:00.000-0400'), row('e2', '2026-08-05T10:30:00.000-0400'),
                row('e3', '2026-08-07T11:00:00.000-0400')]
        [g] = fix.plan(rows, state_for(rows, [V1]))
        self.assertIsNone(g['widen'])
        self.assertEqual([(c['start'], c['stop'], c['visitType'], c['location']) for c in g['create']], [
            (fix.parse_dt('2026-08-05T09:10:00'), fix.parse_dt('2026-08-05T10:30:00'), 'vt', 'loc'),
            (fix.parse_dt('2026-08-07T11:00:00'), fix.parse_dt('2026-08-07T11:00:00'), 'vt', 'loc')])
        targets = {e['row']['encounter']: e['target'] for e in g['encounters']}
        self.assertEqual(targets['e1'], targets['e2'])
        self.assertEqual(targets['e1'], fix.new_visit_uuid('v1', fix.parse_dt('2026-08-05T00:00:00').date()))
        self.assertNotEqual(targets['e1'], targets['e3'])

    def test_new_visit_uuid_is_the_same_every_run_and_differs_per_day_and_visit(self):
        d1, d2 = fix.parse_dt('2026-08-05T00:00:00').date(), fix.parse_dt('2026-08-06T00:00:00').date()
        self.assertEqual(fix.new_visit_uuid('v1', d1), fix.new_visit_uuid('v1', d1))
        self.assertEqual(len({fix.new_visit_uuid('v1', d1), fix.new_visit_uuid('v1', d2),
                              fix.new_visit_uuid('v2', d1)}), 3)

    def test_clinic_same_day_after_stop_or_before_start_widens(self):
        rows = [row('e1', '2026-08-03T15:00:00.000-0400'),
                row('e2', '2026-08-03T07:00:00.000-0400', reason='before start'),
                row('e3', '2026-07-27T09:00:00.000-0400', reason='before start')]
        [g] = fix.plan(rows, state_for(rows, [V1]))
        self.assertEqual((g['widen']['start'], g['widen']['stop']),
                         (fix.parse_dt('2026-08-03T07:00:00'), fix.parse_dt('2026-08-03T15:00:00')))
        self.assertEqual([e['targetKind'] for e in g['encounters']], ['original visit', 'original visit', 'new visit'])

    def test_an_existing_visit_covering_the_encounter_is_used(self):
        rows = [row('e1', '2026-08-05T09:00:00.000-0400')]
        other = server_visit('v-other', '2026-08-05T08:00:00.000-0400', '2026-08-05T17:00:00.000-0400')
        [g] = fix.plan(rows, state_for(rows, [V1, other]))
        self.assertEqual(g['create'], [])
        self.assertEqual([(e['action'], e['target']) for e in g['encounters']], [('link', 'v-other')])

    def test_a_new_visit_that_would_overlap_another_is_skipped(self):
        rows = [row('e1', '2026-08-05T09:00:00.000-0400'), row('e2', '2026-08-05T15:00:00.000-0400')]
        other = server_visit('v-other', '2026-08-05T10:00:00.000-0400', '2026-08-05T11:00:00.000-0400')
        [g] = fix.plan(rows, state_for(rows, [V1, other]))
        self.assertEqual(g['create'], [])
        self.assertEqual({e['action'] for e in g['encounters']}, {'skip'})
        self.assertIn('overlap', g['encounters'][0]['note'])

    def test_widening_that_would_overlap_another_visit_is_skipped(self):
        rows = [row('e1', '2026-08-09T09:00:00.000-0400', admission=ADM)]
        other = server_visit('v-other', '2026-08-05T10:00:00.000-0400', '2026-08-05T11:00:00.000-0400')
        [g] = fix.plan(rows, state_for(rows, [V1, other]))
        self.assertIsNone(g['widen'])
        self.assertEqual(actions([g]), [('e1', 'skip', '', 'widening the visit would overlap 1 other visit(s)')])

    def test_an_overlap_that_was_already_there_does_not_block_widening(self):
        rows = [row('e1', '2026-08-04T09:00:00.000-0400', admission=ADM)]
        other = server_visit('v-other', '2026-08-03T09:00:00.000-0400', '2026-08-03T10:00:00.000-0400')
        [g] = fix.plan(rows, state_for(rows, [V1, other]))
        self.assertTrue(g['widen']['needed'])

    def test_widening_by_more_than_the_limit_is_skipped(self):
        rows = [row('e1', '2026-12-20T09:00:00.000-0400', admission=ADM)]
        [g] = fix.plan(rows, state_for(rows, [V1]), max_widen_days=14)
        self.assertEqual(actions([g]), [('e1', 'skip', '', 'widening the visit by more than 14 days')])
        [g] = fix.plan(rows, state_for(rows, [V1]), max_widen_days=None)
        self.assertTrue(g['widen']['needed'])

    def test_changes_since_the_migration_are_skipped(self):
        rows = [row('e1', '2026-08-05T09:00:00.000-0400'), row('e2', '2026-08-06T09:00:00.000-0400'),
                row('e3', '2026-08-07T09:00:00.000-0400'), row('e4', '2026-08-08T09:00:00.000-0400'),
                row('e5', '2026-08-09T09:00:00.000-0400')]
        encounters = [server_encounter('e1', '2026-08-05T09:30:00.000-0400'),
                      server_encounter('e2', '2026-08-06T09:00:00.000-0400', voided=True),
                      server_encounter('e3', '2026-08-07T09:00:00.000-0400', visit='v-hand'),
                      server_encounter('e4', '2026-08-08T09:00:00.000-0400', patient='p2')]
        [g] = fix.plan(rows, state_for(rows, [V1], encounters))
        self.assertEqual([(e['row']['encounter'], e['note']) for e in g['encounters']], [
            ('e1', 'encounter date changed since the migration'), ('e2', 'encounter voided'),
            ('e3', 'encounter already has another visit (fixed by hand?)'),
            ('e4', 'encounter belongs to another patient on the server'), ('e5', 'encounter not on the server')])

    def test_visit_dates_changed_since_the_migration_skips_widening(self):
        rows = [row('e1', '2026-08-03T15:00:00.000-0400')]
        changed = server_visit('v1', '2026-08-03T08:00:00.000-0400', '2026-08-03T13:00:00.000-0400')
        [g] = fix.plan(rows, state_for(rows, [changed]))
        self.assertEqual(actions([g]), [('e1', 'skip', '', 'visit dates changed since the migration')])

    def test_missing_or_voided_visit_skips_the_group(self):
        rows = [row('e1', '2026-08-05T09:00:00.000-0400')]
        [g] = fix.plan(rows, state_for(rows, []))
        self.assertEqual(actions([g]), [('e1', 'skip', '', 'visit not on the server or voided')])
        voided = server_visit('v1', '2026-08-03T08:00:00.000-0400', '2026-08-03T12:00:00.000-0400', voided=True)
        [g] = fix.plan(rows, state_for(rows, [voided]))
        self.assertEqual(actions([g])[0][1], 'skip')

    def test_a_visit_planned_for_another_visit_of_the_patient_counts_as_existing(self):
        v2 = server_visit('v2', '2026-08-04T08:00:00.000-0400', '2026-08-04T12:00:00.000-0400')
        v2_row = lambda e, at: row(e, at, visit='v2', start='2026-08-04T08:00:00.000-0400',
                                   stop='2026-08-04T12:00:00.000-0400')
        rows = [row('e1', '2026-08-05T09:00:00.000-0400'), row('e1b', '2026-08-05T11:00:00.000-0400'),
                v2_row('e2', '2026-08-05T08:30:00.000-0400'),   # with e4: 08:30-11:30 would overlap v1's 09-11
                v2_row('e3', '2026-08-05T10:00:00.000-0400'),   # inside v1's new visit
                v2_row('e4', '2026-08-05T11:30:00.000-0400')]
        g1, g2 = fix.plan(rows, state_for(rows, [V1, v2]))
        self.assertEqual(len(g1['create']), 1)
        self.assertEqual(g2['create'], [])
        self.assertEqual([(e['row']['encounter'], e['action'], e['target']) for e in g2['encounters']],
                         [('e2', 'skip', ''), ('e3', 'link', g1['create'][0]['uuid']), ('e4', 'skip', '')])

    def test_a_rerun_finds_what_the_first_run_did(self):
        rows = [row('e1', '2026-08-03T15:00:00.000-0400'), row('e2', '2026-08-05T09:00:00.000-0400')]
        new_uuid = fix.new_visit_uuid('v1', fix.parse_dt('2026-08-05T00:00:00').date())
        widened = server_visit('v1', '2026-08-03T08:00:00.000-0400', '2026-08-03T15:00:00.000-0400')
        created = server_visit(new_uuid, '2026-08-05T09:00:00.000-0400', '2026-08-05T09:00:00.000-0400')
        encounters = [server_encounter('e1', '2026-08-03T15:00:00.000-0400', visit='v1'),
                      server_encounter('e2', '2026-08-05T09:00:00.000-0400', visit=new_uuid)]
        [g] = fix.plan(rows, state_for(rows, [widened, created], encounters))
        self.assertFalse(g['widen']['needed'])
        self.assertFalse(g['create'][0]['needed'])
        self.assertEqual([e['action'] for e in g['encounters']], ['done', 'done'])

    def test_dates_without_a_zone_or_millis_parse(self):
        self.assertEqual(fix.parse_dt('2026-08-03T00:00:00'), fix.parse_dt('2026-08-03T00:00:00.000-0500'))
        self.assertIsNone(fix.parse_dt(''))


# ---------------------------------------------------------------------------------------------------------------
# A fake OpenMRS REST API with core's date rules for visits and encounters

class FakeOpenmrs:
    def __init__(self, visits, encounters, allow_overlapping=True, page_size=100):
        self.visits = {v['uuid']: dict(v) for v in visits}
        self.encounters = {e['uuid']: dict(e) for e in encounters}
        self.allow_overlapping = allow_overlapping
        self.page_size = page_size
        self.posts = []
        self.fail_post = None   # path prefix whose POST fails
        self.patients = {}
        self.identifier_types = {fix.ZL_EMR_ID_TYPE_UUID: {'display': 'ID ZL EMR'}}

    def _visit_errors(self, v):
        start, stop = fix.parse_dt(v['startDatetime']), fix.parse_dt(v['stopDatetime'])
        if stop and start > stop:
            return 'Visit.error.endDateBeforeStartDate'
        for e in self.encounters.values():
            if (e.get('visit') or {}).get('uuid') == v['uuid'] and not e['voided']:
                at = fix.parse_dt(e['encounterDatetime'])
                if at < start or (stop and at > stop):
                    return 'Visit.encountersCannotBeBeforeStartDate/AfterStopDate'
        if not self.allow_overlapping:
            for o in self.visits.values():
                if o['uuid'] != v['uuid'] and o['patient'] == v['patient'] and not o['voided'] and fix.overlaps(
                        start, stop, fix.parse_dt(o['startDatetime']), fix.parse_dt(o['stopDatetime'])):
                    return 'Visit.visitCannotOverlapAnotherVisitOfTheSamePatient'

    def handle(self, method, path, query, body):
        if path == 'session':
            return 200, {'authenticated': True}
        m = re.fullmatch(r'(patient|patientidentifiertype)/([^/]+)', path)
        if m and method == 'GET':
            found = (self.patients if m.group(1) == 'patient' else self.identifier_types).get(m.group(2))
            return (200, found) if found else (404, {'error': {'message': 'not found'}})
        if self.fail_post and method == 'POST' and path.startswith(self.fail_post):
            return 500, {'error': {'message': 'boom'}}
        m = re.fullmatch(r'(visit|encounter)(?:/([^/]+))?', path)
        if not m:
            return 404, {'error': {'message': 'no such resource'}}
        kind, uuid = m.groups()
        store = self.visits if kind == 'visit' else self.encounters
        if method == 'GET' and uuid:
            if uuid not in store:
                return 404, {'error': {'message': 'not found'}}
            obj = dict(store[uuid])
            if kind == 'encounter' and obj.get('visit') and 'startDatetime' in query.get('v', [''])[0]:
                obj['visit'] = self.visits[obj['visit']['uuid']]
            return 200, obj
        if method == 'GET':
            found = [v for v in self.visits.values() if v['patient']['uuid'] == query['patient'][0]]
            start = int(query.get('startIndex', ['0'])[0])
            page = found[start:start + self.page_size]
            links = []
            if start + self.page_size < len(found):
                links.append({'rel': 'next', 'uri': 'http://%s/ws/rest/v1/visit?%s' % (
                    self.host, urllib.parse.urlencode({'patient': query['patient'][0], 'v': query['v'][0],
                                                       'startIndex': start + self.page_size}))})
            return 200, {'results': page, 'links': links}
        self.posts.append((path, body))
        if kind == 'visit' and uuid:
            updated = dict(self.visits[uuid], **body)
            error = self._visit_errors(updated)
            if error:
                return 400, {'error': {'message': 'Invalid Submission', 'globalErrors': [{'message': error}]}}
            self.visits[uuid] = updated
            return 200, updated
        if kind == 'visit':
            created = {'uuid': body['uuid'], 'startDatetime': body['startDatetime'],
                       'stopDatetime': body['stopDatetime'], 'voided': False, 'patient': {'uuid': body['patient']},
                       'visitType': {'uuid': body['visitType']}, 'location': {'uuid': body.get('location')}}
            if created['uuid'] in self.visits:
                return 400, {'error': {'message': 'duplicate uuid'}}
            error = self._visit_errors(created)
            if error:
                return 400, {'error': {'message': error}}
            self.visits[created['uuid']] = created
            return 201, created
        enc = self.encounters[uuid]
        v = self.visits[body['visit']]
        at = fix.parse_dt(enc['encounterDatetime'])
        if v['patient'] != enc['patient'] or not fix.covers(fix.to_visit(v), at):
            return 400, {'error': {'message': 'Encounter.datetimeShouldBeInVisitDatesRange'}}
        enc['visit'] = {'uuid': body['visit']}
        return 200, enc


@contextlib.contextmanager
def serve(fake):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _do(self, method):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.split('/ws/rest/v1/', 1)[1]
            length = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            status, payload = fake.handle(method, path, urllib.parse.parse_qs(parsed.query), body)
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._do('GET')

        def do_POST(self):
            self._do('POST')

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    fake.host = '127.0.0.1:%d/openmrs' % httpd.server_port
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://%s' % fake.host
    finally:
        httpd.shutdown()
        httpd.server_close()


def write_rows(path, rows):
    with open(path, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


class EndToEndTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = os.path.join(self.tmp.name, 'encounters-outside-visit-test.csv')
        os.environ['OPENMRS_PASSWORD'] = 'test'
        # A hospital stay shortened (v1), a clinic visit closed back to its first day (v2)
        self.rows = [row('e1', '2026-08-04T09:00:00.000-0400', admission=ADM),
                     row('e2', '2026-08-05T09:00:00.000-0400', admission=ADM),
                     row('e3', '2026-08-10T15:00:00.000-0400', visit='v2', start='2026-08-10T08:00:00.000-0400',
                         stop='2026-08-10T12:00:00.000-0400'),
                     row('e4', '2026-08-12T09:10:00.000-0400', visit='v2', start='2026-08-10T08:00:00.000-0400',
                         stop='2026-08-10T12:00:00.000-0400'),
                     row('e5', '2026-08-12T10:30:00.000-0400', visit='v2', start='2026-08-10T08:00:00.000-0400',
                         stop='2026-08-10T12:00:00.000-0400')]
        write_rows(self.csv, self.rows)
        visits = [V1, server_visit('v2', '2026-08-10T08:00:00.000-0400', '2026-08-10T12:00:00.000-0400')]
        encounters = [server_encounter('adm', '2026-08-03T09:00:00.000-0400', visit='v1')]
        encounters += [server_encounter(r['encounter'], r['encounterDatetime']) for r in self.rows]
        self.fake = FakeOpenmrs(visits, encounters, allow_overlapping=False)

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop('OPENMRS_PASSWORD', None)

    def run_main(self, url, *flags):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fix.main([self.csv, '--server', url, '--user', 'admin', '--out-dir', self.tmp.name] + list(flags))
        return code, out.getvalue()

    def read_output(self, kind):
        [name] = sorted(f for f in os.listdir(self.tmp.name) if '-%s-' % kind in f and f.endswith('.csv'))[-1:]
        with open(os.path.join(self.tmp.name, name)) as f:
            return list(csv.DictReader(f))

    def test_dry_run_changes_nothing_and_writes_the_plan(self):
        with serve(self.fake) as url:
            code, out = self.run_main(url)
            self.assertEqual(self.fake.posts, [])
            self.assertEqual(code, 0)
            self.assertIn('dry run, nothing changed', out)
            self.assertNotIn('e1', out)   # console shows counts, not uuids
            self.assertFalse([f for f in os.listdir(self.tmp.name) if '-verify-' in f])
            plan = self.read_output('plan')
            self.assertEqual(sorted(r['action'] for r in plan),
                             ['create visit', 'link encounter', 'link encounter', 'link encounter',
                              'link encounter', 'link encounter', 'widen visit', 'widen visit'])
            code, _ = self.run_main(url, '--verify')
            self.assertEqual(code, 1)
            self.assertEqual({r['status'] for r in self.read_output('verify')}, {'FAIL'})

    def test_apply_fixes_everything_then_a_rerun_does_nothing(self):
        with serve(self.fake) as url:
            code, out = self.run_main(url, '--apply')
            self.assertEqual(code, 0, out)
            self.assertEqual({r['status'] for r in self.read_output('verify')}, {'OK'})
            self.assertEqual(self.fake.visits['v1']['stopDatetime'], '2026-08-05T09:00:00.000')
            self.assertEqual(self.fake.visits['v2']['stopDatetime'], '2026-08-10T15:00:00.000')
            new = [v for v in self.fake.visits.values() if v['uuid'] not in ('v1', 'v2')]
            self.assertEqual([(v['startDatetime'], v['stopDatetime'], v['location']['uuid']) for v in new],
                             [('2026-08-12T09:10:00.000', '2026-08-12T10:30:00.000', 'loc')])
            self.assertEqual({r['encounter']: r['visitKind'] for r in self.read_output('verify')},
                             {'e1': 'original visit', 'e2': 'original visit', 'e3': 'original visit',
                              'e4': 'new visit', 'e5': 'new visit'})
            posts = len(self.fake.posts)
            code, out = self.run_main(url, '--apply')
            self.assertEqual(code, 0, out)
            self.assertEqual(len(self.fake.posts), posts)
            code, out = self.run_main(url, '--verify')
            self.assertEqual(code, 0, out)

    def test_a_failure_stops_its_group_and_a_rerun_finishes(self):
        self.fake.fail_post = 'encounter/e4'
        with serve(self.fake) as url:
            code, out = self.run_main(url, '--apply')
            self.assertEqual(code, 1)
            log = self.read_output('changes')
            self.assertEqual([r['action'] for r in log if r['originalVisit'] == 'v2'],
                             ['widen visit', 'create visit', 'link encounter', 'FAILED'])
            self.fake.fail_post = None
            code, out = self.run_main(url, '--apply')
            self.assertEqual(code, 0, out)
            self.assertEqual(len([v for v in self.fake.visits if v not in ('v1', 'v2')]), 1)

    def test_visit_search_follows_pages(self):
        self.fake.page_size = 1
        with serve(self.fake) as url:
            code, out = self.run_main(url, '--apply')
        self.assertEqual(code, 0, out)

    def cleanup_text(self):
        [name] = [f for f in os.listdir(self.tmp.name) if '-cleanup-' in f]
        self.assertTrue(name.endswith('.txt'))
        with open(os.path.join(self.tmp.name, name)) as f:
            return f.read()

    def test_encounters_left_out_go_to_a_cleanup_text_with_only_the_identifier(self):
        # e1/e2: e2 is 10 days after the stay (over a 5-day limit); e4/e5: another visit is in the way of a new one
        self.fake.visits['v-way'] = server_visit('v-way', '2026-08-12T10:00:00.000-0400',
                                                 '2026-08-12T10:15:00.000-0400')
        self.fake.encounters['e2']['encounterDatetime'] = '2026-08-14T09:00:00.000-0400'
        self.rows[1]['encounterDatetime'] = '2026-08-14T09:00:00.000-0400'
        write_rows(self.csv, self.rows)
        for e in self.fake.encounters.values():
            e.update(encounterType={'display': 'Konsiltasyon'}, location={'display': 'Saint-Marc (HSN)'},
                     encounterProviders=[{'voided': False, 'provider': {'display': 'Provider Name'}}])
        for v in self.fake.visits.values():
            v.update(visitType={'uuid': 'vt', 'display': 'Clinic or hospital visit'},
                     location={'uuid': 'loc', 'display': 'Saint-Marc (HSN)'})
        self.fake.patients['p1'] = {'uuid': 'p1', 'display': 'Y2A4CX - Patient Name', 'identifiers': [
            {'identifier': 'OLD1', 'preferred': False, 'voided': False, 'identifierType': {'uuid': 'other'}},
            {'identifier': 'Y2A4CX', 'preferred': True, 'voided': False,
             'identifierType': {'uuid': fix.ZL_EMR_ID_TYPE_UUID}}]}
        with serve(self.fake) as url:
            code, out = self.run_main(url, '--apply', '--max-widen-days', '5')
            self.assertEqual(code, 1)
            self.assertIn('Cleanup list (4 encounters', out)
            text = self.cleanup_text()
        for unwanted in ('Name', 'OLD1', 'p1', 'v1', 'e1'):
            self.assertNotIn(unwanted, text)
        self.assertIn('4 encounters for 1 patient.', text)
        self.assertEqual(text.count('Patient ID ZL EMR: Y2A4CX'), 1)
        stay = text[text.index('(hospital stay)'):]
        self.assertIn('2026-08-03 08:00 to 2026-08-03 12:00', ' '.join(stay[:stay.index('Encounters not')].split()))
        self.assertIn('    - 2026-08-04 09:00  Konsiltasyon (Saint-Marc (HSN))', stay)
        self.assertIn('    - 2026-08-14 09:00  Konsiltasyon', stay)
        flat = ' '.join(text.split())
        self.assertIn('change the visit dates to 2026-08-03 08:00 to 2026-08-14 09:00', flat)
        self.assertIn('they need a visit of their own (2026-08-12 09:10 to 2026-08-12 10:30), which would overlap '
                      'another visit of the patient (2026-08-12 10:00 to 2026-08-12 10:15)', flat)
        self.assertTrue(all(len(line) <= 78 for line in text.splitlines()))

    def test_the_changes_report_describes_every_encounter_by_patient(self):
        self.fake.visits['v-way'] = server_visit('v-way', '2026-08-12T10:00:00.000-0400',
                                                 '2026-08-12T10:15:00.000-0400')
        self.fake.patients['p1'] = {'uuid': 'p1', 'identifiers': [
            {'identifier': 'Y2A4CX', 'preferred': True, 'voided': False,
             'identifierType': {'uuid': fix.ZL_EMR_ID_TYPE_UUID}}]}
        with serve(self.fake) as url:
            self.run_main(url, '--apply')
            [name] = [f for f in os.listdir(self.tmp.name) if '-changes-' in f and f.endswith('.txt')]
            with open(os.path.join(self.tmp.name, name)) as f:
                text = f.read()
        flat = ' '.join(text.split())
        for unwanted in ('p1', 'v1', 'e1', 'v-way'):
            self.assertNotIn(unwanted, text)
        self.assertIn('5 encounters for 1 patient: 3 now in a visit, 2 still to fix by hand, 0 voided.', flat)
        self.assertEqual(text.count('Patient ID ZL EMR: Y2A4CX'), 1)
        self.assertIn('Visit dates changed to 2026-08-03 08:00 to 2026-08-05 09:00 (stop 45 hours later).', flat)
        self.assertIn('These 2 encounters were added to this visit, after changing its dates: '
                      '- 2026-08-04 09:00', flat)
        self.assertIn('Visit dates changed to 2026-08-10 08:00 to 2026-08-10 15:00 (stop 3 hours later).', flat)
        self.assertIn('This encounter was added to this visit, after changing its dates: - 2026-08-10 15:00', flat)
        self.assertIn('These 2 encounters still need fixing by hand: - 2026-08-12 09:10', flat)
        self.assertTrue(all(len(line) <= 78 for line in text.splitlines()))

    def test_no_cleanup_list_when_everything_is_fixed(self):
        with serve(self.fake) as url:
            code, out = self.run_main(url, '--apply')
        self.assertEqual(code, 0, out)
        self.assertFalse([f for f in os.listdir(self.tmp.name) if '-cleanup-' in f])

    def test_login_failure_mentions_2fa(self):
        self.fake.handle = lambda *a: (200, {'authenticated': False})
        with serve(self.fake) as url:
            with self.assertRaises(SystemExit) as ctx:
                self.run_main(url)
        self.assertIn('two-factor', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
