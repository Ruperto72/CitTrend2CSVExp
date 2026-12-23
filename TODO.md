# TODO

## Design decisions needed

- [ ] **DST.** The CSV uses local time. When DST ends the same local hour occurs
  twice; the import's `ciCheckTimeOrder` drops the second one (one hour lost per
  year). The import also builds times as `StrToDate(date) + StrToTime(time)`; if
  `StrToTime` returns seconds since midnight, samples after the switch are shifted
  by one hour on both DST days. Options: export in UTC and convert in the import
  (needs a reliable Cicode UTC conversion), or add a UTC-seconds column to the CSV.
- [ ] **Re-importing event trends duplicates events** (`TrnEventSetTableMS` with
  `EventNo = 0` appends). Completely imported files are skipped via the `.done`
  marker, but an aborted file is imported again from the start. Proposal: skip
  events that are not newer than the newest event already in the trend.

## Verify on a Plant SCADA server

- [x] Table order of `TrnSetTable` (periodic): `ciNewestFirst = 1` verified
  2026-12-17 with a real batch import (values at the correct times).
- [x] Table order of `TrnEventSetTableMS` (event): `ciNewestFirst = 1` works
  (verified 2026-12-20 with real imports on the customer's servers).
- [x] Signature `TrnSetTable(Tag, Time, Period, Length, Table, Milliseconds)`:
  works (verified 2026-12-17).
- [x] Signature `TrnEventSetTableMS(Tag, EventNo, Period, Length, Table, TimeTable, MSTable)`:
  works (verified 2026-12-20).
- [x] `.missing` marker: the existence check with `TrnGetPeriod` works (verified 2026-12-20).
- [ ] But on 2026-12-23 (import in the display client process) `TrnGetPeriod` returned
  `0` with `err=300` for every trend, also for trends that accepted all writes. Check
  the new "pending error discarded" value in the log: if it is 0, `TrnGetPeriod` really
  fails there, and `.missing` markers written by that process may be wrong.
- [ ] Stale error values: 16 files got `err=275` on the last block although `TrnSetTable`
  returned `n` (no `.done` marker). Fixed by `_TrnErrTrap()` (discards the pending
  error before each trapped call); verify that `IsError()` resets the value and that
  those files now get `.done`.
- [ ] Data missing in some trends after a point in time (e.g. `1006_AS5_KB2_VME1_GT4T`
  after 2026-11-26 13:20) although the import log shows every block written
  (`ret = n`, `err=0`) to the end of the file. Check the trend server's syslog.
- [ ] Whether the `Period` argument of `TrnSetTable` accepts fractions of a second
  (sub-second trends).
- [ ] What `TrnSetTable` does when the block spacing differs from the trend's
  configured sample period.
- [ ] `StrToTime` semantics (time of day vs. full time) and whether `StrToReal`
  always uses `.` as decimal separator.
- [ ] Whether `TrnSetTable` overwrites existing samples, so that re-importing an
  aborted periodic file (no `.done` marker) gives no duplicates.
- [x] Compile `TrnImportCSV.ci` (compiled and run on a server 2026-12-17).

## Verify against real Citect data

- [ ] Periodic files: samples are limited to `FilePointer`.
  If `FilePointer` is the 0-based index of the newest sample, the last sample of
  each data file is lost.
- [ ] `check_file_time_range`: assumes header `EndTime` is the latest possible
  sample time (periodic) / newest sample time (event). If real data gives many
  "time outside data file time range" warnings, the assumption is wrong.

## Improvements

- [ ] Automated tests with synthetic trend files (generator used during
  development was not kept in the project).
- [ ] Larger import blocks (`ciBlockSize`, the six module arrays); the table order
  is verified for periodic and event trends.
