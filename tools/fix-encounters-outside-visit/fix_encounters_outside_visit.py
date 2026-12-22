#!/usr/bin/env python3
"""Link encounters that a site merge imported without their visit back to a visit, over the OpenMRS REST API.

HAI-1328: the migration to ZL Central imports an encounter without its visit when the encounter is dated outside
the visit (mostly visit dates edited after the encounters were entered). The export lists them in
encounters-outside-visit-<site>.csv. For each listed encounter this script:

- hospital stay (the visit has an admission): widens the visit to cover its encounters, then links them to it
- clinic visit: an encounter on the visit's first or last day widens the visit to cover it; an encounter on another
  day gets a new visit for that day (same type and location, first to last encounter of the day)
- an encounter that another visit of the patient already covers is linked to that visit
- anything else (a change would overlap another visit, data changed since the migration, ...) is skipped and
  listed, for fixing by hand

Modes: dry run (default, only reads), --apply (changes, then verifies), --verify (only reads). Output CSVs hold
patient, encounter and visit uuids: treat them as patient data. The console shows counts only.

Standard library only. Requires two-factor authentication to be off for the user.
"""
import argparse
import base64
import csv
import datetime
import getpass
import http.cookiejar
import json
import os
import sys
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter, defaultdict, OrderedDict

REQUIRED_COLUMNS = ['patient', 'encounter', 'encounterDatetime', 'reason', 'visit', 'visitStart', 'visitStop',
                    'visitHasAdmission']

# New visits get a uuid derived from the original visit's uuid and the day, so a re-run finds the visit it
# created before instead of creating another.
NEW_VISIT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, 'https://github.com/PIH/pihemr/tools/fix-encounters-outside-visit')

ENCOUNTER_REP = 'custom:(uuid,encounterDatetime,voided,patient:(uuid),visit:(uuid))'
VISIT_REP = 'custom:(uuid,startDatetime,stopDatetime,voided,patient:(uuid),visitType:(uuid),location:(uuid))'

DEFAULT_MAX_WIDEN_DAYS = 14


# ---------------------------------------------------------------------------------------------------------------
# Dates. All dates come from the same server, so they are compared on wall-clock time (like the export does) and
# sent without a zone, which the server reads in its own zone.

def parse_dt(value):
    """'2026-08-03T08:00:00.000-0400' (or without millis / zone) -> naive wall-clock datetime; '' -> None."""
    if not value:
        return None
    return datetime.datetime.strptime(value.strip()[:19], '%Y-%m-%dT%H:%M:%S')


def format_dt(value):
    return value.strftime('%Y-%m-%dT%H:%M:%S.000') if value else ''


def overlaps(start_a, stop_a, start_b, stop_b):
    """Inclusive, like core's VisitValidator; a stop of None is open-ended."""
    return (stop_b is None or start_a <= stop_b) and (stop_a is None or start_b <= stop_a)


def covers(visit, at):
    return visit['start'] <= at and (visit['stop'] is None or at <= visit['stop'])


def new_visit_uuid(original_visit_uuid, day):
    return str(uuid.uuid5(NEW_VISIT_NAMESPACE, '%s/%s' % (original_visit_uuid, day.isoformat())))


# ---------------------------------------------------------------------------------------------------------------
# Input

def read_rows(path):
    with open(path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit('%s: missing column(s) %s' % (path, ', '.join(missing)))
        rows = []
        seen = set()
        for row in reader:
            if not row.get('encounter') or row['encounter'] in seen:
                continue
            seen.add(row['encounter'])
            rows.append(row)
        return rows


# ---------------------------------------------------------------------------------------------------------------
# REST

class RestError(Exception):
    def __init__(self, status, message):
        super().__init__('HTTP %s: %s' % (status, message))
        self.status = status


class Rest:
    def __init__(self, server, username, password, timeout=60):
        self.base = server.rstrip('/') + '/ws/rest/v1/'
        self.timeout = timeout
        token = base64.b64encode(('%s:%s' % (username, password)).encode('utf-8')).decode('ascii')
        self.headers = {'Authorization': 'Basic ' + token, 'Accept': 'application/json'}
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _request(self, method, path, params=None, body=None):
        url = path if path.startswith('http') else self.base + path
        if params:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
        data = None
        headers = dict(self.headers)
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                text = resp.read().decode('utf-8')
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode('utf-8', 'replace')
            try:
                error = json.loads(text).get('error', {})
                message = error.get('message') or text
                details = [item.get('message') for items in (error.get('fieldErrors') or {}).values()
                           for item in items]
                details += [item.get('message') for item in (error.get('globalErrors') or [])]
                if any(details):
                    message += ' (' + '; '.join(d for d in details if d) + ')'
            except (ValueError, AttributeError):
                message = text[:300]
            raise RestError(e.code, message) from None

    def get(self, path, params=None):
        return self._request('GET', path, params)

    def get_or_none(self, path, params=None):
        try:
            return self.get(path, params)
        except RestError as e:
            if e.status == 404:
                return None
            raise

    def post(self, path, body):
        return self._request('POST', path, body=body)

    def check_login(self):
        session = self.get('session')
        if not session.get('authenticated'):
            raise SystemExit('Login failed: check the user name and password, and that two-factor authentication '
                             'is off for this user.')

    def search_all(self, path, params):
        """All results of a search, following the next links."""
        results = []
        page = self.get(path, dict(params, limit=100))
        while True:
            results.extend(page.get('results', []))
            nxt = [l['uri'] for l in page.get('links', []) if l.get('rel') == 'next']
            if not nxt:
                return results
            page = self.get(nxt[0])


def to_visit(v):
    return {'uuid': v['uuid'], 'start': parse_dt(v.get('startDatetime')), 'stop': parse_dt(v.get('stopDatetime')),
            'voided': bool(v.get('voided')), 'patient': (v.get('patient') or {}).get('uuid'),
            'visitType': (v.get('visitType') or {}).get('uuid'), 'location': (v.get('location') or {}).get('uuid')}


def to_encounter(e):
    return {'uuid': e['uuid'], 'at': parse_dt(e.get('encounterDatetime')), 'voided': bool(e.get('voided')),
            'patient': (e.get('patient') or {}).get('uuid'), 'visit': (e.get('visit') or {}).get('uuid')}


def load_state(rest, rows):
    """The server's current encounters, original visits and every visit of the affected patients."""
    encounters, visits, patient_visits = {}, {}, {}
    for row in rows:
        e = rest.get_or_none('encounter/' + row['encounter'], {'v': ENCOUNTER_REP})
        encounters[row['encounter']] = to_encounter(e) if e else None
    for visit_uuid in sorted({r['visit'] for r in rows}):
        v = rest.get_or_none('visit/' + visit_uuid, {'v': VISIT_REP})
        visits[visit_uuid] = to_visit(v) if v else None
    for patient_uuid in sorted({r['patient'] for r in rows}):
        found = rest.search_all('visit', {'patient': patient_uuid, 'includeInactive': 'true', 'v': VISIT_REP})
        patient_visits[patient_uuid] = [to_visit(v) for v in found if not v.get('voided')]
    return {'encounters': encounters, 'visits': visits, 'patientVisits': patient_visits}


# ---------------------------------------------------------------------------------------------------------------
# Planning (no server calls: tested on its own)

def plan(rows, state, max_widen_days=DEFAULT_MAX_WIDEN_DAYS):
    """Per original visit: what to change. Returns a list of groups:

    {'visit': uuid, 'patient': uuid, 'hospital': bool,
     'widen': None or {'start', 'stop', 'needed': bool},
     'create': [{'uuid', 'start', 'stop', 'visitType', 'location', 'needed': bool}],
     'encounters': [{'row', 'action': 'link'|'done'|'skip', 'target', 'targetKind', 'note'}]}
    """
    by_visit = OrderedDict()
    for row in rows:
        by_visit.setdefault(row['visit'], []).append(row)
    planned = defaultdict(dict)   # patient -> visit uuid -> the visit as an earlier group leaves it
    groups = []
    for visit_uuid, group_rows in by_visit.items():
        group = _plan_visit(visit_uuid, group_rows, state, max_widen_days, planned[group_rows[0]['patient']])
        for c in group['create']:
            planned[group['patient']][c['uuid']] = {'uuid': c['uuid'], 'start': c['start'], 'stop': c['stop']}
        if group['widen']:
            planned[group['patient']][visit_uuid] = {'uuid': visit_uuid, 'start': group['widen']['start'],
                                                     'stop': group['widen']['stop']}
        groups.append(group)
    return groups


def _skip(row, note, proposed=None, conflicts=None):
    """proposed: the (start, stop) the encounter's visit would have needed; conflicts: the visits in the way."""
    return {'row': row, 'action': 'skip', 'target': '', 'targetKind': '', 'note': note, 'proposed': proposed,
            'conflicts': conflicts or []}


def _plan_visit(visit_uuid, rows, state, max_widen_days, planned):
    """planned: the visits of the patient that earlier groups widen or create, as they will be."""
    patient = rows[0]['patient']
    hospital = any(r['visitHasAdmission'].strip().lower() == 'yes' for r in rows)
    group = {'visit': visit_uuid, 'patient': patient, 'hospital': hospital, 'widen': None, 'create': [],
             'encounters': []}

    original = state['visits'].get(visit_uuid)
    csv_start, csv_stop = parse_dt(rows[0]['visitStart']), parse_dt(rows[0]['visitStop'])
    if original is None or original['voided']:
        group['encounters'] = [_skip(r, 'visit not on the server or voided') for r in rows]
        return group
    if original['patient'] != patient:
        group['encounters'] = [_skip(r, 'visit belongs to another patient on the server') for r in rows]
        return group

    # Encounters that are fine to work on
    candidates = []
    for row in rows:
        enc = state['encounters'].get(row['encounter'])
        at = parse_dt(row['encounterDatetime'])
        if enc is None:
            group['encounters'].append(_skip(row, 'encounter not on the server'))
        elif enc['voided']:
            group['encounters'].append(_skip(row, 'encounter voided'))
        elif enc['patient'] != patient:
            group['encounters'].append(_skip(row, 'encounter belongs to another patient on the server'))
        elif enc['at'] != at:
            group['encounters'].append(_skip(row, 'encounter date changed since the migration'))
        else:
            candidates.append((row, enc, at))

    # Every visit of the patient that this script didn't make: an encounter one of them covers goes there
    days = {at.date() for _, _, at in candidates}
    ours = {visit_uuid} | {new_visit_uuid(visit_uuid, d) for d in days}
    patient_visits = state['patientVisits'].get(patient, [])
    others = [planned.get(v['uuid'], v) for v in patient_visits if v['uuid'] not in ours]
    others += [v for u, v in planned.items() if u not in ours and u not in {pv['uuid'] for pv in patient_visits}]
    existing_new = {v['uuid']: v for v in patient_visits if v['uuid'] in ours and v['uuid'] != visit_uuid}

    remaining = []
    for row, enc, at in candidates:
        covering = [v for v in others if covers(v, at)]
        if len(covering) == 1:
            group['encounters'].append(_target(row, enc, covering[0]['uuid'], 'existing visit',
                                               'another visit of the patient covers it'))
        elif len(covering) > 1:
            group['encounters'].append(_skip(row, '%d other visits of the patient cover it' % len(covering)))
        else:
            remaining.append((row, enc, at))

    # Split: widen the original visit, or a new visit per day
    widen_rows, day_rows = [], defaultdict(list)
    for item in remaining:
        at = item[2]
        if hospital:
            widen_rows.append(item)
        elif csv_stop is not None and at > csv_stop:
            (widen_rows if at.date() == csv_stop.date() else day_rows[at.date()]).append(item)
        elif at < csv_start:
            (widen_rows if at.date() == csv_start.date() else day_rows[at.date()]).append(item)
        else:
            # inside the CSV's visit dates: the visit was already widened on the server, or the CSV is off
            widen_rows.append(item)

    if widen_rows:
        new_start = min([csv_start] + [at for _, _, at in widen_rows])
        new_stop = None if csv_stop is None else max([csv_stop] + [at for _, _, at in widen_rows])
        current = (original['start'], original['stop'])
        problem, clash = None, []
        if current not in ((csv_start, csv_stop), (new_start, new_stop)):
            problem = 'visit dates changed since the migration'
        elif max_widen_days is not None and (
                (csv_start - new_start).days > max_widen_days
                or (csv_stop is not None and (new_stop - csv_stop).days > max_widen_days)):
            problem = 'widening the visit by more than %d days' % max_widen_days
        else:
            clash = [v for v in others if overlaps(new_start, new_stop, v['start'], v['stop'])
                     and not overlaps(csv_start, csv_stop, v['start'], v['stop'])]
            if clash:
                problem = 'widening the visit would overlap %d other visit(s)' % len(clash)
        if problem:
            group['encounters'].extend(_skip(row, problem, (new_start, new_stop), clash) for row, _, _ in widen_rows)
        else:
            group['widen'] = {'start': new_start, 'stop': new_stop, 'needed': current != (new_start, new_stop)}
            group['encounters'].extend(_target(row, enc, visit_uuid, 'original visit', '')
                                       for row, enc, _ in widen_rows)

    for day in sorted(day_rows):
        items = day_rows[day]
        new_uuid = new_visit_uuid(visit_uuid, day)
        start, stop = min(at for _, _, at in items), max(at for _, _, at in items)
        existing = existing_new.get(new_uuid)
        problem, clash = None, []
        if existing and (existing['start'], existing['stop']) != (start, stop):
            problem = 'the visit created by an earlier run has other dates now'
        elif not existing:
            clash = [v for v in others if overlaps(start, stop, v['start'], v['stop'])]
            if clash:
                problem = 'a new visit would overlap %d other visit(s)' % len(clash)
        if problem:
            group['encounters'].extend(_skip(row, problem, (start, stop), clash) for row, _, _ in items)
            continue
        group['create'].append({'uuid': new_uuid, 'start': start, 'stop': stop, 'visitType': original['visitType'],
                                'location': original['location'], 'needed': existing is None})
        group['encounters'].extend(_target(row, enc, new_uuid, 'new visit', '') for row, enc, _ in items)

    order = {r['encounter']: i for i, r in enumerate(rows)}
    group['encounters'].sort(key=lambda e: order[e['row']['encounter']])
    return group


def _target(row, enc, target, kind, note):
    if enc['visit'] == target:
        return {'row': row, 'action': 'done', 'target': target, 'targetKind': kind, 'note': 'already linked'}
    if enc['visit']:
        return _skip(row, 'encounter already has another visit (fixed by hand?)')
    return {'row': row, 'action': 'link', 'target': target, 'targetKind': kind, 'note': note}


# ---------------------------------------------------------------------------------------------------------------
# Applying

def apply_plan(rest, groups):
    """Carries out the plan, group by group; a failure skips the rest of its group. Returns change-log rows."""
    log = []
    for group in groups:
        try:
            if group['widen'] and group['widen']['needed']:
                w = group['widen']
                before = rest.get('visit/' + group['visit'], {'v': VISIT_REP})
                body = {'startDatetime': format_dt(w['start'])}
                if w['stop'] is not None:
                    body['stopDatetime'] = format_dt(w['stop'])
                rest.post('visit/' + group['visit'], body)
                log.append(_log(group, 'widen visit', group['visit'], '',
                                '%s..%s -> %s..%s' % (before.get('startDatetime'), before.get('stopDatetime'),
                                                      format_dt(w['start']), format_dt(w['stop']))))
            for c in group['create']:
                if not c['needed']:
                    continue
                body = {'uuid': c['uuid'], 'patient': group['patient'], 'visitType': c['visitType'],
                        'startDatetime': format_dt(c['start']), 'stopDatetime': format_dt(c['stop'])}
                if c['location']:
                    body['location'] = c['location']
                rest.post('visit', body)
                log.append(_log(group, 'create visit', c['uuid'], '',
                                '%s..%s' % (format_dt(c['start']), format_dt(c['stop']))))
            for e in group['encounters']:
                if e['action'] != 'link':
                    continue
                rest.post('encounter/' + e['row']['encounter'], {'visit': e['target']})
                log.append(_log(group, 'link encounter', e['target'], e['row']['encounter'], e['targetKind']))
        except RestError as err:
            log.append(_log(group, 'FAILED', '', '', str(err)))
    return log


def _log(group, action, visit, encounter, detail):
    return {'time': datetime.datetime.now().isoformat(timespec='seconds'), 'patient': group['patient'],
            'originalVisit': group['visit'], 'action': action, 'visit': visit, 'encounter': encounter,
            'detail': detail}


# ---------------------------------------------------------------------------------------------------------------
# Verifying

def verify(rest, rows):
    """For each listed encounter: does it have a visit of its patient, whose dates cover it?"""
    results = []
    for row in rows:
        result = {'patient': row['patient'], 'encounter': row['encounter'], 'originalVisit': row['visit'],
                  'visit': '', 'visitKind': '', 'status': '', 'note': ''}
        e = rest.get_or_none('encounter/' + row['encounter'],
                             {'v': 'custom:(uuid,encounterDatetime,voided,patient:(uuid),'
                                   'visit:(uuid,startDatetime,stopDatetime,voided,patient:(uuid)))'})
        if e is None:
            result.update(status='FAIL', note='encounter not on the server')
        elif e.get('voided'):
            result.update(status='VOIDED', note='encounter voided')
        elif not e.get('visit'):
            result.update(status='FAIL', note='encounter has no visit')
        else:
            v, at = e['visit'], parse_dt(e.get('encounterDatetime'))
            visit = to_visit(v)
            result['visit'] = visit['uuid']
            result['visitKind'] = ('original visit' if visit['uuid'] == row['visit']
                                   else 'new visit' if visit['uuid'] == new_visit_uuid(row['visit'], at.date())
                                   else 'other visit')
            if visit['voided']:
                result.update(status='FAIL', note='visit voided')
            elif visit['patient'] != (e.get('patient') or {}).get('uuid'):
                result.update(status='FAIL', note='visit belongs to another patient')
            elif not covers(visit, at):
                result.update(status='FAIL', note='encounter outside its visit dates')
            else:
                result['status'] = 'OK'
        results.append(result)
    return results


# ---------------------------------------------------------------------------------------------------------------
# Text reports, grouped by patient (identifier only: no names, no uuids) and by the visit the encounter had in the
# CSV:
# - changes: what the script changed for each encounter in the CSV, to review it, and what is still left to fix
# - cleanup: only the encounters still not in a visit, with what to fix, for the people fixing them by hand

ZL_EMR_ID_TYPE_UUID = 'a541af1e-105c-40bf-b345-ba1fd6a59b85'

REPORT_ENCOUNTER_REP = 'custom:(uuid,encounterDatetime,encounterType:(display),location:(display),form:(display))'
REPORT_VISIT_REP = 'custom:(uuid,startDatetime,stopDatetime,visitType:(display),location:(display))'
REPORT_PATIENT_REP = 'custom:(uuid,identifiers:(identifier,preferred,voided,identifierType:(uuid)))'
WIDTH = 78


def human_dt(value):
    """datetime or REST date -> 'yyyy-MM-dd HH:mm', for people reading the report."""
    if isinstance(value, str):
        value = parse_dt(value)
    return value.strftime('%Y-%m-%d %H:%M') if value else ''


def _range(start, stop):
    return '%s to %s' % (human_dt(start), human_dt(stop) if stop else 'still open')


def _duration(delta):
    hours = int(round(delta.total_seconds() / 3600))
    if hours >= 48:
        return '%d days' % round(hours / 24)
    return '%d hour%s' % (hours, '' if hours == 1 else 's') if hours else 'less than an hour'


def report_items(rest, rows, results, groups, identifier_type):
    """Every encounter of the CSV, grouped by patient, CSV visit and outcome (the visit it is in now, or the reason
    it was left out)."""
    skips = {e['row']['encounter']: e for g in groups for e in g['encounters'] if e['action'] == 'skip'}
    by_encounter = {r['encounter']: r for r in rows}
    identifiers, visits, items = {}, {}, OrderedDict()

    def get_visit(uuid):
        if uuid not in visits:
            visits[uuid] = rest.get_or_none('visit/' + uuid, {'v': REPORT_VISIT_REP}) or {}
        return visits[uuid]

    for result in results:
        row = by_encounter[result['encounter']]
        if row['patient'] not in identifiers:
            p = rest.get_or_none('patient/' + row['patient'], {'v': REPORT_PATIENT_REP}) or {}
            ids = [i for i in p.get('identifiers') or [] if not i.get('voided')
                   and (i.get('identifierType') or {}).get('uuid') == identifier_type]
            ids.sort(key=lambda i: not i.get('preferred'))
            identifiers[row['patient']] = ' / '.join(i['identifier'] for i in ids)
        e = rest.get_or_none('encounter/' + row['encounter'], {'v': REPORT_ENCOUNTER_REP}) or {}
        if result['status'] == 'OK':
            outcome = ('fixed', result['visitKind'], result['visit'])
        elif result['status'] == 'FAIL':
            skip = skips.get(row['encounter'], {})
            outcome = ('left', skip.get('note') or result['note'], skip.get('proposed') or (None, None),
                       tuple((c['start'], c['stop']) for c in skip.get('conflicts') or []))
        else:
            outcome = ('voided',)
        key = (row['patient'], row['visit'])
        if key not in items:
            items[key] = {'identifier': identifiers[row['patient']], 'patient': row['patient'],
                          'visit': get_visit(row['visit']), 'csvStart': parse_dt(row['visitStart']),
                          'csvStop': parse_dt(row['visitStop']),
                          'hospital': row['visitHasAdmission'].strip().lower() == 'yes', 'outcomes': OrderedDict()}
        encounters = items[key]['outcomes'].setdefault(outcome, [])
        if outcome[0] == 'fixed' and outcome[2] != row['visit']:
            get_visit(outcome[2])
        encounters.append({'at': parse_dt(e.get('encounterDatetime') or row['encounterDatetime']),
                           'type': (e.get('encounterType') or {}).get('display', ''),
                           'location': (e.get('location') or {}).get('display', ''),
                           'form': (e.get('form') or {}).get('display', '')})
    for item in items.values():
        for encounters in item['outcomes'].values():
            encounters.sort(key=lambda x: x['at'])
        item['visits'] = visits
    return sorted(items.values(), key=lambda i: (i['identifier'], min(e['at'] for es in i['outcomes'].values()
                                                                      for e in es)))


def _n(n, one, many):
    return one if n == 1 else many


def _wrap(text, indent):
    return textwrap.wrap(text, WIDTH, initial_indent=indent, subsequent_indent=indent + '  ')


def _visit_text(v):
    return '%s, %s, %s' % ((v.get('visitType') or {}).get('display', ''), (v.get('location') or {}).get('display', ''),
                           _range(parse_dt(v.get('startDatetime')), parse_dt(v.get('stopDatetime'))))


def _encounter_lines(encounters, indent):
    lines = []
    for e in encounters:
        details = ', '.join(x for x in (e['location'], e['form'] and 'form ' + e['form']) if x)
        lines += _wrap('- %s  %s%s' % (human_dt(e['at']), e['type'], ' (%s)' % details if details else ''), indent)
    return lines


def what_to_do(problem, proposed, conflicts):
    """Why the script left these encounters out, and what to fix, in plain words."""
    start, stop = proposed
    others = '; '.join(_range(a, b) for a, b in conflicts)
    if problem.startswith('widening the visit by more than'):
        return ['Why not fixed: covering the encounters would make this visit run from %s, a big change to make '
                'without checking.' % _range(start, stop),
                'To fix: if this was really one hospital stay, change the visit dates to %s and add the '
                'encounters to it. If not, put the encounters in a visit of their own (one per day for clinic '
                'encounters).' % _range(start, stop)]
    if problem.startswith('widening the visit would overlap'):
        return ['Why not fixed: covering the encounters would make this visit run from %s, which would overlap '
                'another visit of the patient (%s).' % (_range(start, stop), others),
                'To fix: check whether these encounters belong to that other visit. If so, add them to it '
                '(changing its dates if needed). If not, change the visits\' dates so they don\'t overlap, then add '
                'these encounters to this visit.']
    if problem.startswith('a new visit would overlap'):
        return ['Why not fixed: they need a visit of their own (%s), which would overlap another visit of the '
                'patient (%s).' % (_range(start, stop), others),
                'To fix: most likely these encounters belong to that other visit. Change its dates to cover them '
                'and add them to it.']
    return ['Why not fixed: %s.' % problem,
            'To fix: check the encounters and visit in the EMR and add each encounter to the right visit.']


def _widened_text(item):
    """How the CSV visit's dates changed since the migration (by the script, or by hand)."""
    v = item['visit']
    start, stop = parse_dt(v.get('startDatetime')), parse_dt(v.get('stopDatetime'))
    parts = []
    if start and item['csvStart'] and start != item['csvStart']:
        parts.append('start %s %s' % (_duration(abs(item['csvStart'] - start)),
                                      'earlier' if start < item['csvStart'] else 'later'))
    if stop and item['csvStop'] and stop != item['csvStop']:
        parts.append('stop %s %s' % (_duration(abs(stop - item['csvStop'])),
                                     'later' if stop > item['csvStop'] else 'earlier'))
    return ', '.join(parts)


def report_text(items, identifier_label, source, changes):
    """changes: the changes report (everything); otherwise the cleanup list (only what is left to fix)."""
    if not changes:
        items = [dict(i, outcomes=OrderedDict((k, v) for k, v in i['outcomes'].items() if k[0] == 'left'))
                 for i in items]
        items = [i for i in items if i['outcomes']]
    count = lambda kind: sum(len(es) for i in items for k, es in i['outcomes'].items() if k[0] == kind)
    patients = len({i['patient'] for i in items})
    title = 'Encounters imported without their visit: changes made' if changes else 'Encounters not in any visit'
    lines = [title, '=' * len(title), '', 'From: %s, %s' % (source, datetime.date.today().isoformat())]
    if changes:
        total = count('fixed') + count('left') + count('voided')
        summary = ('%d %s for %d %s: %d now in a visit, %d still to fix by hand, %d voided.'
                   % (total, _n(total, 'encounter', 'encounters'), patients, _n(patients, 'patient', 'patients'),
                      count('fixed'), count('left'), count('voided')))
    else:
        summary = ('%d %s for %d %s. These encounters do not show in the patient\'s visits in the EMR until they '
                   'are added to a visit.' % (count('left'), _n(count('left'), 'encounter', 'encounters'), patients,
                                              _n(patients, 'patient', 'patients')))
    lines += textwrap.wrap(summary, WIDTH) + ['']
    current = None
    for item in items:
        if item['identifier'] != current:
            current = item['identifier']
            lines += ['-' * WIDTH, 'Patient %s: %s' % (identifier_label, current or '(none: patient record %s)'
                                                        % item['patient']), '']
        v = item['visit']
        visit_type = (v.get('visitType') or {}).get('display', '')
        lines += _wrap('Visit: %s%s, %s, %s' % (visit_type, ' (hospital stay)' if item['hospital'] else '',
                                                 (v.get('location') or {}).get('display', ''),
                                                 _range(item['csvStart'], item['csvStop'])), '  ')
        widened = _widened_text(item)
        if changes and widened:
            lines += _wrap('Visit dates changed to %s (%s).' % (
                _range(parse_dt(v.get('startDatetime')), parse_dt(v.get('stopDatetime'))), widened), '    ')
        for outcome, encounters in item['outcomes'].items():
            n = len(encounters)
            these = _n(n, 'This encounter', 'These %d encounters' % n)
            was, them = _n(n, 'was', 'were'), _n(n, 'it', 'them')
            if outcome[0] == 'fixed':
                kind, target = outcome[1], item['visits'].get(outcome[2], {})
                if kind == 'original visit':
                    lines += _wrap('%s %s added to this visit%s:' % (
                        these, was, ', after changing its dates' if widened else ''), '  ')
                elif kind == 'new visit':
                    lines += _wrap('A new visit was created, %s, and %s %s added to it:' % (
                        _visit_text(target), these.lower(), was), '  ')
                else:
                    lines += _wrap('%s %s in another visit of the patient, %s. Either that visit already covered '
                                   '%s, or someone added %s by hand:' % (these, _n(n, 'is', 'are'),
                                                                        _visit_text(target), them, them), '  ')
                lines += _encounter_lines(encounters, '    ')
            elif outcome[0] == 'left':
                lines += _wrap('%s still %s fixing by hand:' % (these, _n(n, 'needs', 'need')) if changes else
                               'Encounters not in any visit:', '  ')
                lines += _encounter_lines(encounters, '    ')
                for text in what_to_do(*outcome[1:]):
                    lines += _wrap(text, '  ')
            else:
                lines += _wrap('%s %s voided since the migration: nothing to do.' % (these, was), '  ')
                lines += _encounter_lines(encounters, '    ')
        lines.append('')
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------------------------------------------
# Output

def plan_rows(groups):
    out = []
    for g in groups:
        kind = 'hospital stay' if g['hospital'] else 'clinic visit'
        if g['widen']:
            out.append({'patient': g['patient'], 'originalVisit': g['visit'], 'visitKind': kind,
                        'encounter': '', 'encounterDatetime': '',
                        'action': 'widen visit' if g['widen']['needed'] else 'visit already widened',
                        'targetVisit': g['visit'], 'targetKind': 'original visit',
                        'start': format_dt(g['widen']['start']), 'stop': format_dt(g['widen']['stop']), 'note': ''})
        for c in g['create']:
            out.append({'patient': g['patient'], 'originalVisit': g['visit'], 'visitKind': kind,
                        'encounter': '', 'encounterDatetime': '',
                        'action': 'create visit' if c['needed'] else 'visit already created',
                        'targetVisit': c['uuid'], 'targetKind': 'new visit',
                        'start': format_dt(c['start']), 'stop': format_dt(c['stop']), 'note': ''})
        for e in g['encounters']:
            out.append({'patient': g['patient'], 'originalVisit': g['visit'], 'visitKind': kind,
                        'encounter': e['row']['encounter'], 'encounterDatetime': e['row']['encounterDatetime'],
                        'action': {'link': 'link encounter', 'done': 'already linked', 'skip': 'SKIP'}[e['action']],
                        'targetVisit': e['target'], 'targetKind': e['targetKind'], 'start': '', 'stop': '',
                        'note': e['note']})
    return out


def write_csv(path, rows, fields):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


PLAN_FIELDS = ['patient', 'originalVisit', 'visitKind', 'encounter', 'encounterDatetime', 'action', 'targetVisit',
               'targetKind', 'start', 'stop', 'note']
LOG_FIELDS = ['time', 'patient', 'originalVisit', 'action', 'visit', 'encounter', 'detail']
VERIFY_FIELDS = ['patient', 'encounter', 'originalVisit', 'visit', 'visitKind', 'status', 'note']


def summarize_plan(groups):
    counts = Counter()
    for g in groups:
        if g['widen']:
            counts['visits to widen' if g['widen']['needed'] else 'visits already widened'] += 1
        for c in g['create']:
            counts['visits to create' if c['needed'] else 'visits already created'] += 1
        for e in g['encounters']:
            if e['action'] == 'skip':
                counts['encounters SKIPPED: ' + e['note']] += 1
            elif e['action'] == 'done':
                counts['encounters already linked'] += 1
            else:
                counts['encounters to link to the ' + e['targetKind']] += 1
    return counts


def print_counts(title, counts):
    print(title)
    for key in sorted(counts):
        print('  %-70s %d' % (key, counts[key]))


# ---------------------------------------------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('csv', help='encounters-outside-visit-<site>.csv from the migration export')
    parser.add_argument('--server', required=True, help='OpenMRS base URL, for example https://host/openmrs')
    parser.add_argument('--user', required=True, help='OpenMRS user name (password: prompted, or OPENMRS_PASSWORD)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='make the changes (default: dry run, nothing changed)')
    mode.add_argument('--verify', action='store_true', help='only check that every listed encounter is in a visit')
    parser.add_argument('--out-dir', default='.', help='where to write the result CSVs (default: here)')
    parser.add_argument('--max-widen-days', type=int, default=DEFAULT_MAX_WIDEN_DAYS,
                        help='skip widening a visit by more than this many days (default %(default)s)')
    parser.add_argument('--identifier-type', default=ZL_EMR_ID_TYPE_UUID,
                        help='uuid of the patient identifier type for the cleanup list (default: ZL EMR ID)')
    args = parser.parse_args(argv)

    rows = read_rows(args.csv)
    password = os.environ.get('OPENMRS_PASSWORD') or getpass.getpass('Password for %s: ' % args.user)
    rest = Rest(args.server, args.user, password)
    rest.check_login()

    stem = os.path.splitext(os.path.basename(args.csv))[0]
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    out = lambda kind: os.path.join(args.out_dir, '%s-%s-%s.csv' % (stem, kind, stamp))
    os.makedirs(args.out_dir, exist_ok=True)
    print('%d encounters in %s' % (len(rows), args.csv))

    # In --verify too: the plan says why an encounter was left out
    groups = plan(rows, load_state(rest, rows), args.max_widen_days)
    if not args.verify:
        plan_file = out('plan')
        write_csv(plan_file, plan_rows(groups), PLAN_FIELDS)
        print_counts('Plan (%s):' % ('applying' if args.apply else 'dry run, nothing changed'), summarize_plan(groups))
        print('Plan: %s' % plan_file)
        if not args.apply:
            return 0
        log = apply_plan(rest, groups)
        log_file = out('changes')
        write_csv(log_file, log, LOG_FIELDS)
        print_counts('Changes made:', Counter(entry['action'] for entry in log))
        print('Changes: %s' % log_file)

    results = verify(rest, rows)
    verify_file = out('verify')
    write_csv(verify_file, results, VERIFY_FIELDS)
    print_counts('Verification:', Counter('%s (%s)' % (r['status'], r['note'] or r['visitKind']) for r in results))
    print('Verification: %s' % verify_file)
    items = report_items(rest, rows, results, groups, args.identifier_type)
    id_type = rest.get_or_none('patientidentifiertype/' + args.identifier_type, {'v': 'custom:(display)'}) or {}
    id_label, source = id_type.get('display') or 'identifier', os.path.basename(args.csv)
    changes_file = out('changes')[:-len('.csv')] + '.txt'
    with open(changes_file, 'w', encoding='utf-8') as f:
        f.write(report_text(items, id_label, source, changes=True))
    print('Changes report (every encounter, with patient identifiers): %s' % changes_file)
    left = sum(len(es) for i in items for k, es in i['outcomes'].items() if k[0] == 'left')
    if left:
        cleanup_file = out('cleanup')[:-len('.csv')] + '.txt'
        with open(cleanup_file, 'w', encoding='utf-8') as f:
            f.write(report_text(items, id_label, source, changes=False))
        print('Cleanup list (%d encounters still not in a visit, with patient identifiers): %s'
              % (left, cleanup_file))
    failed = sum(1 for r in results if r['status'] == 'FAIL')
    return 1 if failed or (args.apply and any(e['action'] == 'FAILED' for e in log)) else 0


if __name__ == '__main__':
    sys.exit(main())
