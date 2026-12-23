# CitTrend2CSVExp

Exports Citect / Plant SCADA trend history (`.HST` master files and their numbered
data files `.001`, `.002`, ...) to CSV, and imports those CSV files into trends on a
new Plant SCADA server.

The export runs on an embedded Python in the folder `python\`: nothing has to be
installed on the server. Settings are in an ini file; trends can be selected with
filters, and plausibility checks skip garbage and zeros in the trend files.

## Migration in short

1. **Old server:** set `hst_folder`, `csv_folder` and `date_format` (the new
   server's date format) in `trend_export.ini` and run `trend_export.bat`.
2. Copy the export folder (`csv_folder`, including its subfolder `Event`) to the
   new server, e.g. to `D:\Trendexport`.
3. **New server:** add `TrnImportCSV.ci` to the project, compile and create the
   trend tags.
4. Import everything with one call, in a task:
   `TaskNew("BatchTrnImportCSVFolder", "^"D:\Trendexport^"", 0);`
   If the import is aborted, run the same call again: imported files are skipped.

## Setup

The embedded Python is not part of the repository. Download the
*Windows embeddable package (64-bit)* of Python 3.15 from
<https://www.python.org/downloads/windows/> and unzip it into a folder `python\`
next to `trend_export.bat`. Only the standard library is used.

## Contents

| File | Purpose |
|---|---|
| `trend_export.bat` | Starts the export with the embedded Python |
| `trend_export.py` | The export script |
| `trend_export.ini` | Export settings |
| `python\` | Embedded Python 3.15.3 (x64) |
| `TrnImportCSV.ci` | Cicode for importing the CSV files into Plant SCADA trends |

Copy the whole folder to the old server for the export. Everything is resolved
relative to the folder.

## Export

1. Edit `trend_export.ini`: set at least `hst_folder` (folder with the `.HST` files,
   subfolders are searched too) and `csv_folder`.
2. Run `trend_export.bat`.

One CSV file is written per trend: periodic trends in `csv_folder`, event
trends in its subfolder `Event`. Existing CSV files are overwritten by default
(`existing_files`).

```
DATE,TIME,<trend tag>
2023-11-14,23:13:20.000,1.5
```

### Settings (`trend_export.ini`)

`[Export]`

| Key | Values | Meaning |
|---|---|---|
| `hst_folder` | path(s) | Folder(s) with HST files, searched recursively. Several: one per line, indented |
| `include`, `exclude` | patterns | Trend selection, `*` and `?`, matches trend name or path below `hst_folder` |
| `csv_folder` | path | Output folder, created if missing. Event trends go to its subfolder `Event` |
| `timezone` | `local` / `utc` | Timestamps in the CSV. The import requires `local` |
| `include_na_gated` | `yes` / `no` | Include `<NA>` and `<GATED>` samples |
| `date_format` | strftime | Date format, must match the importing server |
| `existing_files` | `ask` / `overwrite` / `skip` | Existing CSV files (default `overwrite`). `ask` needs a terminal |
| `cicode_file` | path | Generate a Cicode file with `TrnImportCSV()` calls for the exported trends |

`[Checks]`: plausibility checks against garbage and zeros in the trend files

| Key | Default | Meaning |
|---|---|---|
| `skip_nan_inf` | `yes` | Skip NaN / infinite values |
| `earliest`, `latest` | `1990-01-01`, now + 1 day | Skip samples outside the time window |
| `check_file_time_range` | `yes` | Skip samples outside the data file's own start/end time |
| `min_value`, `max_value` | empty | Skip values outside the limits |
| `warn_on_file_header` | `yes` | Warn about implausible file headers |
| `invalid_logname` | `filename` | Invalid trend tag in a data file: use the HST file name, or `keep` |
| `skip_bad_hst_entries` | `yes` | Skip bad entries in an HST file instead of failing the trend |

Relative paths are resolved from the ini file's folder. Everything skipped is
reported as a warning with a count per reason.

### Command line

Command line arguments take precedence over the ini file.

```
trend_export.bat                                  all settings from trend_export.ini
trend_export.bat D:\Data -o D:\Out -y             other input/output folder, overwrite
trend_export.bat -i Tank_* -x *_test              filter
trend_export.bat C:\Citect\Data\cpu.hst           a single trend
trend_export.bat --no-checks                      no plausibility checks
trend_export.bat --help                           all options
```

Exit code: `0` everything exported without warnings, `1` errors or warnings,
`130` cancelled. A CSV file is only replaced when its trend was exported
completely; a cancelled export leaves no partial files.

Timestamps are converted to local time per sample (DST aware). The decimal point
is always `.` and the date format is `date_format`, independent of the Windows
regional settings.

## Import (Plant SCADA)

1. Adjust the settings at the top of `TrnImportCSV.ci`, add it to the project and compile.
2. Create the trend tags in the new project (same names as in the CSV headers).
3. Run the import in a task, as a user with the trends' privilege. One call
   imports the export folder as periodic trends and its subfolder `Event` as
   event trends:

```cicode
TaskNew("BatchTrnImportCSVFolder", "^"D:\Trendexport^"", 0);
```

Alternative: the Cicode file generated by the export (`cicode_file`) calls
`TrnImportCSV()` for every file with its trend type. It contains absolute paths
from the export machine, so it only works if the folder has the same path on the
new server.

A file imported completely without failed samples gets a marker file
`<file>.csv.done` (tag and counters) and is skipped by later runs, so an aborted
import can simply be started again. Aborted or failed files get no marker and are
imported again from the start. Delete the `.done` files to import again.

If not a single sample of a file could be written and its trend tag does not exist on
the new server, the file gets a marker `<file>.csv.missing` instead and is skipped
by later runs as well (`ciMarkMissingTrend`). The batch summary counts these files as
"trend not found". Delete the `.missing` files to try them again, e.g. after
creating the trends.

Progress, errors and skipped samples per reason are written to the syslog (`ErrLog`)
and the Kernel (`TraceMsg`); the amount is set by `ciTraceLevel`.

| Function | Purpose |
|---|---|
| `BatchTrnImportCSVFolder(sFolder, bEventTrend)` | Import all `*.csv`: `-1` (default) folder as periodic + `Event` subfolder as event trends; `0` / `1` only the folder, as periodic / event |
| `TrnImportCSVTag(sFile, sTag, bEventTrend)` | Import one file, optionally into another tag |
| `TrnImportCSV(sFile, -1, bEventTrend)` | Used by the generated Cicode file |
| `TrnImportCSVTest(sTag, iPeriodSec, sStart, bEventTrend)` | Writes 1, 2, 3 to a test trend |
| `TrnImportCSVAbort()` | Stop the running import |
| `TrnImportCSVReset()` | Clear the lock if an import task was killed |

### Import settings

MODULE variables in the "Settings" section at the top of `TrnImportCSV.ci`
(change and recompile):

| Variable | Default | Purpose |
|---|---|---|
| `ciSkipNanInf` | `1` | Skip NaN / infinite values |
| `csEarliest` | `"1990-01-01"` | Skip samples before this time (server's date format, optional `HH:MM[:SS]`); `""` = no limit |
| `csLatest` | `""` | Skip samples after this time; `""` = now + 1 day |
| `ciUseMinValue`, `crMinValue` | `0`, `0` | Skip values below `crMinValue` if enabled |
| `ciUseMaxValue`, `crMaxValue` | `0`, `0` | Skip values above `crMaxValue` if enabled |
| `ciCheckTimeOrder` | `1` | Skip samples not later than the previous one |
| `ciAbortAfterFailedBlocks` | `3` | Abort a file after this many consecutive failed blocks; `0` = never |
| `ciSkipImported` | `1` | Skip files with a `.done` or `.missing` marker, write `.done` after a complete import |
| `ciMarkMissingTrend` | `1` | Write `<file>.missing` if nothing could be written and the trend tag does not exist (needs `ciSkipImported = 1`); files with a `.missing` marker are skipped like `.done` files |
| `ciTraceLevel` | `1` | `0` = summaries and errors, `1` = + start, folders, progress, effective time limits, the trend's period, first skipped line per reason, first and last block and written time range per file, `2` = + every block and the first skipped lines per file |
| `ciTraceEveryLines` | `10000` | With `ciTraceLevel >= 1`: progress every this many lines; `0` = off |

### Verifying the table order

The table order (`ciNewestFirst = 1`) is verified for periodic and event trends on
Plant SCADA servers. To test it on another version, write a known pattern to a
test trend (10 s period):

```cicode
TaskNew("TrnImportCSVTest", "^"TEST_IMPORT^",10,^"2026-12-16 08:00:00^",0", 0);
```

Expected: value **1** at 08:00:00, **2** at 08:00:10, **3** at 08:00:20.

| Result | Action |
|---|---|
| 1, 2, 3 at the expected times | OK |
| 3, 2, 1 at 08:00:20, :30, :40 | Set `ciNewestFirst = 0` in `TrnImportCSV.ci`, recompile, test again |
| 3, 2, 1 at 08:00:00, :10, :20 | The `Time` argument must be changed (see TODO.md) |
| Nothing written | See the error code in the syslog |

Test event trends the same way with the last argument `1`.

## Known limitations

See `TODO.md`. Most important: the duplicated local hour when DST ends, and
re-importing an event trend adds its events again.
