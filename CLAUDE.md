# CLAUDE.md

Citect / Plant SCADA trend migration: `trend_export.py` exports `.HST` trend history
to CSV, `TrnImportCSV.ci` imports the CSV into trends on a new Plant SCADA server.
User documentation: `README.md`. Open items: `TODO.md` (keep it updated).

The export is a port of the VB6 tool in the parent folder (`../*.cls`, `../*.bas`,
`../Reader.frm`). That source is the reference for the binary file formats.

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

## File format notes (from the VB6 source)

- VB6 `Get` reads UDTs packed: use little-endian `struct` formats without padding.
- 8-byte times are 100 ns ticks since 1601-01-01 UTC (VB reads them as Currency,
  i.e. ms). 2-byte times are Citect seconds since 1970.
- `<NA>` / `<GATED>` are special bit patterns (8-byte) or -32001 / -32002 (2-byte).
- Version field of a data file is at byte offset 138.

## Cicode notes

- No `ELSE IF` keyword: nested `IF` inside `ELSE`, one `END` per `IF`.
- `SELECT CASE` uses literal values, not variables.
- All import state is module-level; `mbBusy` allows one import at a time.
- Trend function signatures and table order are **not verified** (see TODO.md).
  Do not present them as verified.

## Testing

- No automated tests yet. During development, synthetic HST/data files were
  generated with Python `struct` (packed headers as in the VB6 UDTs) to cover
  2-/8-byte, periodic/event, garbage and zeros. Put test files in a temp folder,
  never in the project.
- Run tests with the embedded Python too: `trend_export.bat ...`.
- Cicode cannot be compiled here; say so when changing it.
