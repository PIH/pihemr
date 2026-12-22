# fix-encounters-outside-visit

Links encounters that a site merge imported without their visit back to a visit, through the OpenMRS REST API.
[HAI-1328](https://pihemr.atlassian.net/browse/HAI-1328).

When a site is merged into ZL Central, an encounter dated outside its visit (before the visit's start or after its
stop) is imported without the visit, so it doesn't show in the patient's visits. This mostly happens when someone
edited the visit's dates after the encounters were entered. The migration export lists these encounters in
`encounters-outside-visit-<site>.csv` (written by `src/services/encountersOutsideVisit.js` in
[openmrs-tools-importer-exporter](https://github.com/PIH/openmrs-tools-importer-exporter)). This script takes that
CSV and fixes them on the target server.

## What it does

For each visit in the CSV:

- **Hospital stay** (the visit has an admission encounter): the visit's start and stop are widened to cover its
  encounters, and the encounters are linked to it.
- **Clinic visit**: an encounter on the visit's first or last day widens the visit to cover it. Encounters on
  other days get a new visit for each day, with the original visit's type and location. It runs from the
  first to the last encounter that day.
- An encounter that another visit of the patient already covers is linked to that visit instead.

It skips, and lists, anything it can't safely change:

- a widened or new visit would overlap another visit of the patient
- widening a visit by more than 14 days (`--max-widen-days`)
- the encounter or visit changed since the migration (dates, voided, already linked to another visit)

Fix the skipped ones by hand.

New visits get a uuid derived from the original visit's uuid and the day. That makes the script safe to run again,
for example after a failure part of the way through: it finds what an earlier run did and only does what is left.

## Before you run it

- Two-factor authentication must be off for the user you run it as.
- The user needs to view patients, visits and encounters, add and edit visits, and edit encounters. A system
  administrator account works.
- Python 3.8 or later. It uses only the standard library, so there is nothing to install.

## Running it

```
./fix_encounters_outside_visit.py encounters-outside-visit-hsn.csv --server https://<host>/openmrs --user <user>
```

The password is prompted for, or read from the `OPENMRS_PASSWORD` environment variable. Don't put it on the command
line.

| Mode | Changes the server | Writes |
|---|---|---|
| (default) dry run | no | `<csv>-plan-<time>.csv`: every change it would make, and every skipped encounter with the reason |
| `--apply` | yes | the plan, `<csv>-changes-<time>.csv` (each change made, with the visit's dates before and after a widening), then the verification |
| `--verify` | no | `<csv>-verify-<time>.csv`: for each encounter, its visit now and whether the visit's dates cover it |

After `--apply` or `--verify` it also writes two text reports, grouped by patient and by the encounter's visit in the
CSV. Patients are named by ZL EMR ID only, with no names or uuids (`--identifier-type` picks another identifier
type):

- `<csv>-changes-<time>.txt`, for reviewing the result: for every encounter in the CSV, what happened to it. It
  shows the visit's dates at the migration and now (and by how much they were widened), or the new visit it went
  into, or another visit of the patient. Encounters still not in a visit are listed with why and what to fix. The
  report is built from the server's current state, so `--verify` gives it for an earlier `--apply` too, and hand
  fixes made since then show up in it.
- `<csv>-cleanup-<time>.txt`, for the people fixing what is left by hand: only the encounters still not in a
  visit (date, type, location, form), why the script left them out, and what to fix in the EMR.

Use `--out-dir` to write the CSVs somewhere else. The usual order is a dry run, a review of the plan, `--apply`, and
then a check of the verification.

The exit code is 1 when a change failed or an encounter is still not in a visit that covers it. Skipped encounters
show up as failures in the verification until someone fixes them by hand.

**The output CSVs hold patient, encounter and visit uuids, and the text reports hold patient identifiers: treat
them as patient data.** The console shows counts only.

## Undoing a change

The changes CSV has what is needed: the visit's dates before a widening, the new visits created, and the
encounters linked. To undo, set the dates back, unlink the encounters (or void the new visit), in the user
interface or over REST.

## Tests

```
python3 -m unittest test_fix_encounters_outside_visit
```

The tests run the planning on its own, then the whole script against a small fake OpenMRS REST server that
applies core's date rules for visits and encounters. They use made-up data only.
