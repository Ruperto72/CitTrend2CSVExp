# CLAUDE.md

CitTrend2CSVExp (GitHub: `Ruperto72/CitTrend2CSVExp`), Citect / Plant SCADA trend
migration: `trend_export.py` exports `.HST` trend history
to CSV, `TrnImportCSV.ci` imports the CSV into trends on a new Plant SCADA server.
User documentation: `README.md`. Open items: `TODO.md` (keep it updated).

The binary file formats are documented by the parsing code in `trend_export.py`
(`MASTER_FMT`, `_header_struct`, `DataFile`) and the notes below.

## Conventions

- Code, comments, messages, CLI options and ini keys are in **English**. Talk to
  the user in Swedish.
- `trend_export.py` uses only the standard library: it must run on the embedded
  Python in `python\` (no pip, no tkinter).
- `TrnImportCSV.ci` must stay **ASCII-only** (Cicode files are ANSI).
- The CSV format (`DATE,TIME,<tag>` then `date,HH:MM:SS.mmm,value`, CRLF, cp1252)
  is the contract between export and import: change both sides together.
- Export settings: `trend_export.ini` (`[Export]`, `[Checks]`). Command line
  options override the ini file. New settings go into the ini file, the README
  table and `--help`.
- Import settings: MODULE variables in the "Settings" section of
  `TrnImportCSV.ci` (no ini file). New settings go there and into the README table.

## File format notes

- Headers are packed: use little-endian `struct` formats without padding.
- 8-byte times are 100 ns ticks since 1601-01-01 UTC. 2-byte times are Citect
  seconds since 1970.
- `<NA>` / `<GATED>` are special bit patterns (8-byte) or -32001 / -32002 (2-byte).
- Version field of a data file is at byte offset 138.

## Output layout

- `trend_export.py` writes periodic trends to the export folder and event trends to
  its subfolder `Event` (`EVENT_SUBFOLDER`). `BatchTrnImportCSVFolder` with the
  default `bEventTrend = -1` relies on this layout (`csEventFolder`): change both
  sides together.
- The import writes a `<file>.csv.done` marker after a complete import and skips
  files that have one.

## Cicode notes

- No `ELSE IF` keyword: nested `IF` inside `ELSE`, one `END` per `IF`.
- `SELECT CASE` uses literal values, not variables.
- All import state is module-level; `mbBusy` allows one import at a time.
- Trend function signatures and table order are **not verified** (see TODO.md).
  Do not present them as verified.

## Testing

- No automated tests yet. During development, synthetic HST/data files were
  generated with Python `struct` (packed headers as parsed in `trend_export.py`) to cover
  2-/8-byte, periodic/event, garbage and zeros. Put test files in a temp folder,
  never in the project.
- Run tests with the embedded Python too: `trend_export.bat ...`.
- Cicode cannot be compiled here; say so when changing it.
