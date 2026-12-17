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

- [ ] Table order of `TrnSetTable` / `TrnEventSetTableMS` with `TrnImportCSVTest`
  (`ciNewestFirst`, see README). If the result is "3, 2, 1 at the correct times",
  the `Time` argument in `_TrnFlush` must be the oldest sample with the table
  oldest first.
- [ ] Signatures: `TrnSetTable(Tag, Time, Period, Length, Table, Milliseconds)`,
  `TrnEventSetTableMS(Tag, EventNo, Period, Length, Table, TimeTable, MSTable)`.
- [ ] Whether the `Period` argument of `TrnSetTable` accepts fractions of a second
  (sub-second trends).
- [ ] What `TrnSetTable` does when the block spacing differs from the trend's
  configured sample period.
- [ ] `StrToTime` semantics (time of day vs. full time) and whether `StrToReal`
  always uses `.` as decimal separator.
- [ ] Whether `TrnSetTable` overwrites existing samples, so that re-importing an
  aborted periodic file (no `.done` marker) gives no duplicates.
- [ ] Compile `TrnImportCSV.ci` (never compiled yet).

## Verify against real Citect data

- [x] Compare the export of a real trend with the original VB6 tool. Done
  2026-12-17 (a real periodic trend): identical output.
- [ ] Periodic files: samples are limited to `FilePointer` (inherited from VB6).
  If `FilePointer` is the 0-based index of the newest sample, the last sample of
  each data file is lost.
- [ ] `check_file_time_range`: assumes header `EndTime` is the latest possible
  sample time (periodic) / newest sample time (event). If real data gives many
  "time outside data file time range" warnings, the assumption is wrong.

## Improvements

- [ ] Automated tests with synthetic trend files (generator used during
  development was not kept in the project).
- [ ] `BatchTrnImportCSVFolder` could detect the trend type itself instead of the
  `bEventTrend` argument (e.g. a type marker in the CSV or the generated Cicode).
- [ ] Larger import blocks (`ciBlockSize`, the six module arrays) once the table
  order is verified.
