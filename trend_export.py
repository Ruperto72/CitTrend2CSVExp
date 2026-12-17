#!/usr/bin/env python3
"""Citect Trend Export.

Exports Citect trend history (.HST master + numbered data files) to CSV, one CSV per
trend: periodic trends in the export folder, event trends in its subfolder Event.
Settings in trend_export.ini.
"""

import argparse
import configparser
import fnmatch
import glob
import math
import os
import re
import struct
import sys
from datetime import datetime, timedelta, timezone

# Trend versions
TWO_BYTE_ORIGINAL = 0
TWO_BYTE_PRE_V500 = 1
TWO_BYTE_V500 = 2
TWO_BYTE_V531 = 3
EIGHT_BYTE_V531 = 4
TWO_BYTE_V600 = 5
EIGHT_BYTE_V600 = 6

TWO_BYTE_VERSIONS = (TWO_BYTE_ORIGINAL, TWO_BYTE_PRE_V500, TWO_BYTE_V500, TWO_BYTE_V531, TWO_BYTE_V600)
EIGHT_BYTE_VERSIONS = (EIGHT_BYTE_V531, EIGHT_BYTE_V600)

PERIODIC_TREND = 0
EVENT_TREND = 4
EVENT_SUBFOLDER = "Event"       # event trend CSVs, see BatchTrnImportCSVFolder

# 8-byte <NA>/<GATED> are stored as int64 bit patterns
INVALID_DATA8 = -75058848482373
GATED_DATA8 = -93823560602966
INVALID_DATA2 = -32001
GATED_DATA2 = -32002

TICKS_PER_MS = 10000                 # file times are 100 ns ticks since 1601-01-01 UTC
EPOCH_1601 = datetime(1601, 1, 1, tzinfo=timezone.utc)
CITECT_TO_1601_SECONDS = 11644473600  # 1970-01-01 - 1601-01-01

MASTER_FMT = struct.Struct("<128s8shh4sihhhh20s")


def _header_tail(logname_len, eight_byte):
    # Fields after title/name (+scales): id, filetype, version, startevno, logname, mode, area,
    # priv, historytype, sampleperiod, engunits, format, starttime, endtime, datalength,
    # filepointer, endevno
    if eight_byte:
        return f"8shhq12x{logname_len}sihhhi8siqqiiq6x"
    return f"8shhi{logname_len}sihhhi8siiiiii2x"


def _header_struct(prefix, version):
    layouts = {
        TWO_BYTE_ORIGINAL: (32, False), TWO_BYTE_PRE_V500: (32, False),
        TWO_BYTE_V500: (32, False), TWO_BYTE_V531: (32, False),
        EIGHT_BYTE_V531: (64, True), TWO_BYTE_V600: (80, False), EIGHT_BYTE_V600: (80, True),
    }
    if version not in layouts:
        return None
    logname_len, eight_byte = layouts[version]
    if prefix == "hst":
        name_len = 272 if eight_byte else 144
        return struct.Struct(f"<{name_len}s" + _header_tail(logname_len, eight_byte))
    return struct.Struct("<112s4f" + _header_tail(logname_len, eight_byte))


class TrendError(Exception):
    pass


class UserCancelled(Exception):
    pass


def to_null(b):
    i = b.find(b"\0")
    return (b if i < 0 else b[:i]).decode("cp1252", errors="replace")


def clean(b):
    out = []
    for c in b:
        if c == 0:
            break
        if c == 9:
            out.append("<TAB>")
        elif c == 10:
            out.append("<LF>")
        elif c == 13:
            out.append("<CR>")
        elif c == 26:
            out.append("<SUB>")
        elif 32 <= c <= 127:
            out.append(chr(c))
        else:
            out.append(f"<{c}>")
    return "".join(out)


def citect_seconds_to_ticks(sec, ms=0):
    return ((sec + CITECT_TO_1601_SECONDS) * 1000 + ms) * TICKS_PER_MS


def header_time_to_ticks(raw, eight_byte):
    return raw if eight_byte else citect_seconds_to_ticks(raw)


TICKS_PER_SECOND = 1000 * TICKS_PER_MS
VALID_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


class Checks:
    """Plausibility checks, set from [Checks] in the ini file."""

    def __init__(self):
        self.skip_nan_inf = True
        self.earliest_ticks = local_to_ticks(datetime(1990, 1, 1))
        self.latest_ticks = None          # None = now + 1 day, set in finalize()
        self.file_time_range = True
        self.min_value = None
        self.max_value = None
        self.header_warnings = True
        self.bad_logname = "filename"     # filename | keep
        self.skip_bad_hst_entries = True

    def finalize(self):
        if self.latest_ticks is None:
            self.latest_ticks = local_to_ticks(datetime.now() + timedelta(days=1))

    def disable_all(self):
        self.skip_nan_inf = False
        self.earliest_ticks = None
        self.latest_ticks = float("inf")
        self.file_time_range = False
        self.min_value = self.max_value = None
        self.header_warnings = False
        self.bad_logname = "keep"
        self.skip_bad_hst_entries = False

    def time_ok(self, ticks):
        return ((self.earliest_ticks is None or ticks >= self.earliest_ticks)
                and ticks <= self.latest_ticks)


def local_to_ticks(dt_naive_local):
    delta = dt_naive_local.astimezone(timezone.utc) - EPOCH_1601
    return (delta.days * 86400 + delta.seconds) * TICKS_PER_SECOND + delta.microseconds * 10


def read_hst(path, checks):
    """Return (data file numbers sorted by start time, warnings)."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < MASTER_FMT.size:
        raise TrendError(f"HST file is too short: {path}")
    (_title, _id, _ftype, version, _a, _mode, _history, nfiles, _next, addon, _b) = \
        MASTER_FMT.unpack_from(data, 0)
    if nfiles < 1:
        raise TrendError(f"The header file '{path}' is corrupt. # Files is < 1")
    hs = _header_struct("hst", version)
    if hs is None:
        raise TrendError(f"Unknown trend version in HST file: {version}")

    eight_byte = version in EIGHT_BYTE_VERSIONS
    files = []
    pos = MASTER_FMT.size
    for _ in range(nfiles + addon):
        if pos + hs.size > len(data):
            break
        fields = hs.unpack_from(data, pos)
        pos += hs.size
        name = to_null(fields[0])
        start_ticks = header_time_to_ticks(fields[13], eight_byte)
        files.append((name, start_ticks))
    files = files[:nfiles]

    warnings = []
    if len(files) < nfiles:
        warnings.append(f"HST file declares {nfiles} data files but contains only {len(files)} entries")

    numbered = []
    seen = set()
    for idx, (name, start) in enumerate(files):
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        try:
            num = int(ext)
            if num < 0:
                raise ValueError
        except ValueError:
            msg = f"invalid data file name in HST entry {idx + 1}: '{clean(name.encode('cp1252', 'replace'))}'"
            if not checks.skip_bad_hst_entries:
                raise TrendError(msg)
            warnings.append(msg + ", entry skipped")
            continue
        if num in seen:
            msg = f"data file {num:03d} appears more than once in the HST file"
            if not checks.skip_bad_hst_entries:
                raise TrendError(msg)
            warnings.append(msg + ", duplicate skipped")
            continue
        seen.add(num)
        if checks.header_warnings and not checks.time_ok(start):
            warnings.append(f"implausible start time for data file {num:03d} in the HST file, sort order may be wrong")
        numbered.append((start, num))
    if not numbered:
        raise TrendError("HST file contains no valid data file entries")
    numbered.sort(key=lambda t: t[0])
    return [n for _, n in numbered], warnings


class DataFile:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        if len(self.data) < 140:
            raise TrendError("File is too short to be a trend file")
        (version,) = struct.unpack_from("<h", self.data, 138)
        hs = _header_struct("data", version)
        if hs is None:
            raise TrendError("This is not a valid trend file. It may be a log file or an unsupported "
                             f"format. Version = {version}")
        if len(self.data) < hs.size:
            raise TrendError("File is too short for its header")
        f = hs.unpack_from(self.data, 0)
        self.header_size = hs.size
        (self.eng_zero, self.eng_full) = (f[3], f[4])
        self.version = f[7]
        self.eight_byte = self.version in EIGHT_BYTE_VERSIONS
        self.start_ev_no = f[8]
        self.logname_raw = f[9]
        self.history_type = f[13]
        period_raw = f[14]
        self.sample_period_ms = period_raw * 1000 if self.version < TWO_BYTE_V500 else period_raw
        self.start_ticks = header_time_to_ticks(f[17], self.eight_byte)
        self.end_ticks = header_time_to_ticks(f[18], self.eight_byte)
        self.file_pointer = f[20]
        self.end_ev_no = f[21]

        if self.history_type not in (PERIODIC_TREND, EVENT_TREND):
            raise TrendError(f"Unknown history type: {self.history_type}")

    def time_range_ok(self, checks):
        return self.start_ticks <= self.end_ticks and checks.time_ok(self.start_ticks) \
            and checks.time_ok(self.end_ticks)

    def check_header(self, checks):
        """Return (warnings, fatal). fatal means the file cannot give correct data and is skipped."""
        warnings = []
        if self.history_type == PERIODIC_TREND and self.sample_period_ms <= 0:
            return [f"implausible sample period ({self.sample_period_ms} ms), file skipped"], True
        if not checks.header_warnings:
            return warnings, False
        if self.history_type == PERIODIC_TREND and self.file_pointer < 0:
            warnings.append(f"negative file pointer ({self.file_pointer}), no samples exported")
        if self.history_type == EVENT_TREND and self.end_ev_no < self.start_ev_no:
            warnings.append(f"end event number ({self.end_ev_no}) is less than start event number "
                            f"({self.start_ev_no}), no samples exported")
        if not self.eight_byte and not (self.eng_zero == 0 and self.eng_full == 32000):
            if not (math.isfinite(self.eng_zero) and math.isfinite(self.eng_full)) or self.eng_zero == self.eng_full:
                warnings.append(f"implausible scaling (EngZero={self.eng_zero}, EngFull={self.eng_full})")
        if checks.file_time_range and not self.time_range_ok(checks):
            warnings.append("implausible start/end time in file header, times checked against earliest/latest only")
        return warnings, False

    @property
    def sample_size(self):
        if self.history_type == EVENT_TREND:
            return 16 if self.eight_byte else 12
        return 8 if self.eight_byte else 2

    def _sample_bytes(self):
        size = self.sample_size
        payload = self.data[self.header_size:]
        # Sample count rounded half to even; a short last sample is padded with zeros
        count = round(len(payload) / size)
        need = count * size
        if len(payload) < need:
            payload = payload + b"\0" * (need - len(payload))
        return memoryview(payload[:need]), count

    def samples(self):
        """Yield (ticks, value) for every initialized sample; value is a number, "<NA>" or "<GATED>"."""
        mv, count = self._sample_bytes()
        if self.history_type == PERIODIC_TREND:
            limit = max(0, min(count, self.file_pointer))
            period_ticks = self.sample_period_ms * TICKS_PER_MS
            if self.eight_byte:
                vals = mv.cast("d")[:limit].tolist()
                bits = mv.cast("q")[:limit].tolist()
                for i in range(limit):
                    yield self.start_ticks + i * period_ticks, sample8(vals[i], bits[i])
            else:
                vals = mv.cast("h")[:limit].tolist()
                for i in range(limit):
                    yield self.start_ticks + i * period_ticks, self.sample2(vals[i])
        else:
            limit = max(0, min(count, self.end_ev_no - self.start_ev_no))
            if self.eight_byte:
                d = mv.cast("d")
                q = mv.cast("q")
                for i in range(limit):
                    yield q[2 * i + 1], sample8(d[2 * i], q[2 * i])
            else:
                ints = mv.cast("i")
                for i in range(limit):
                    value, sec, ms = ints[3 * i], ints[3 * i + 1], ints[3 * i + 2]
                    yield citect_seconds_to_ticks(sec, ms), self.sample2(value)

    def sample2(self, raw):
        if raw == INVALID_DATA2:
            return "<NA>"
        if raw == GATED_DATA2:
            return "<GATED>"
        if self.eng_zero == 0 and self.eng_full == 32000:
            return raw
        return (self.eng_full - self.eng_zero) * (raw / 32000.0) + self.eng_zero


def sample8(value, bits):
    if bits == INVALID_DATA8:
        return "<NA>"
    if bits == GATED_DATA8:
        return "<GATED>"
    return value


def format_value(value):
    return str(value) if isinstance(value, int) else format_double(value)


def format_double(x):
    """15 significant digits, '.' as decimal separator."""
    if x != x:
        return "NaN"
    if x in (float("inf"), float("-inf")):
        return "INF" if x > 0 else "-INF"
    if x == 0:
        return "0"
    return f"{x:.15G}"


class TimeFormatter:
    def __init__(self, local, date_format):
        self.local = local
        self.date_format = date_format
        self._offset_cache = {}

    def _utc_offset(self, dt_utc):
        # DST-aware local offset, cached per half hour
        key = int(dt_utc.timestamp()) // 1800
        off = self._offset_cache.get(key)
        if off is None:
            try:
                off = dt_utc.astimezone().utcoffset()
            except (OSError, OverflowError, ValueError):
                off = datetime.now().astimezone().utcoffset()
            self._offset_cache[key] = off
        return off

    def __call__(self, ticks):
        """Return 'date,time.ms', or None if the timestamp cannot be represented."""
        q, r = divmod(ticks, TICKS_PER_MS)
        if r > TICKS_PER_MS // 2 or (r == TICKS_PER_MS // 2 and q % 2):
            q += 1
        seconds, ms = divmod(q, 1000)
        try:
            dt = EPOCH_1601 + timedelta(seconds=seconds)
            if self.local:
                dt = dt + self._utc_offset(dt)
            return f"{dt.strftime(self.date_format)},{dt.strftime('%H:%M:%S')}.{ms:03d}"
        except (OverflowError, ValueError, OSError):
            return None


def trend_tag(df, hst_path, checks, warnings):
    tag = clean(df.logname_raw)
    if VALID_TAG_RE.match(tag):
        return tag
    if checks.bad_logname == "filename":
        fallback = os.path.splitext(os.path.basename(hst_path))[0]
        warnings.append(f"invalid log name '{tag}' in data file, HST file name '{fallback}' used as tag")
        return fallback
    warnings.append(f"invalid log name '{tag}' in data file")
    return tag


def export_trend(hst_path, csv_path, drop_na_gated, fmt_time, checks):
    """Export one trend. The CSV is written to a temp file and only replaces csv_path
    when at least one data file was read; otherwise TrendError is raised and nothing is left behind.
    Returns (samples written, list of warnings, True if event trend)."""
    numbers, warnings = read_hst(hst_path, checks)
    base = os.path.splitext(hst_path)[0]
    written = 0
    files_read = 0
    is_event = False
    dropped = {"invalid timestamp": 0, "time outside earliest/latest": 0, "time outside data file time range": 0,
               "NaN/infinite value": 0, "value outside min/max": 0}
    tolerance = TICKS_PER_SECOND       # 2-byte headers store whole seconds, samples have ms
    tmp_path = csv_path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="cp1252", errors="replace", newline="\r\n") as out:
            for idx, num in enumerate(numbers, 1):
                data_path = f"{base}.{num:03d}"
                if not os.path.isfile(data_path):
                    warnings.append(f"data file missing: {data_path}")
                    continue
                print(f"  [{idx}/{len(numbers)}] {data_path}", file=sys.stderr)
                try:
                    df = DataFile(data_path)
                except (TrendError, OSError) as e:
                    warnings.append(f"{data_path}: {e}")
                    continue
                header_warnings, fatal = df.check_header(checks)
                warnings += [f"{os.path.basename(data_path)}: {w}" for w in header_warnings]
                if fatal:
                    continue
                if files_read == 0:
                    out.write(f"DATE,TIME,{trend_tag(df, hst_path, checks, warnings)}\n")
                    is_event = df.history_type == EVENT_TREND
                files_read += 1

                use_file_range = checks.file_time_range and df.time_range_ok(checks)
                lo, hi = df.start_ticks - tolerance, df.end_ticks + tolerance
                for ticks, value in df.samples():
                    if isinstance(value, str):
                        if drop_na_gated:
                            continue
                    else:
                        if checks.skip_nan_inf and not math.isfinite(value):
                            dropped["NaN/infinite value"] += 1
                            continue
                        if (checks.min_value is not None and value < checks.min_value) or \
                                (checks.max_value is not None and value > checks.max_value):
                            dropped["value outside min/max"] += 1
                            continue
                    if not checks.time_ok(ticks):
                        dropped["time outside earliest/latest"] += 1
                        continue
                    if use_file_range and not (lo <= ticks <= hi):
                        dropped["time outside data file time range"] += 1
                        continue
                    stamp = fmt_time(ticks)
                    if stamp is None:
                        dropped["invalid timestamp"] += 1
                        continue
                    text = value if isinstance(value, str) else format_value(value)
                    out.write(f"{stamp},{text}\n")
                    written += 1
        if files_read == 0:
            raise TrendError("no data file could be read, no CSV created")
        os.replace(tmp_path, csv_path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    warnings += [f"{n} samples skipped: {reason}" for reason, n in dropped.items() if n]
    return written, warnings, is_event


def trend_is_event(hst_path, checks):
    """Trend type from the first readable data file, or None if it cannot be determined."""
    try:
        numbers, _ = read_hst(hst_path, checks)
    except (TrendError, OSError):
        return None
    base = os.path.splitext(hst_path)[0]
    for num in numbers:
        try:
            return DataFile(f"{base}.{num:03d}").history_type == EVENT_TREND
        except (TrendError, OSError):
            continue
    return None


def cicode_string(text):
    """Escape text for a Cicode string literal (^ is the escape character)."""
    return text.replace("^", "^^").replace('"', '^"')


def write_cicode(path, csv_files):
    """csv_files: list of (csv path, is_event)."""
    n = len(csv_files)
    lines = [
        "//Automatically generated code for importing trend CSV files.",
        "//This file can be deleted after using it.",
        "FUNCTION BatchTrnImportCSV()\r\n",
        '    INT hForm = FormNew("Batch Trend Import", 45, 1, 8+256);',
        '    INT hPrompt = FormPrompt(0, 0, StrFill("X", 41));',
        "    FormRead(1);",
        "    ErrSet(1);\r\n",
    ]
    body = ""
    for i, (csv, is_event) in enumerate(csv_files, 1):
        body += (f'\tFormSetText(hForm, hPrompt, "{i}/{n} {cicode_string(csv[-35:])}");\r\n'
                 f'\tTrnImportCSV("{cicode_string(csv)}", -1, {1 if is_event else 0});\r\n\r\n')
    lines += [body, "    FormDestroy(hForm);", "END\r\n"]
    with open(path, "w", encoding="cp1252", errors="replace", newline="") as f:
        for line in lines:
            f.write(line + "\r\n")


def cicode_csv_path(csv_path):
    return os.path.splitext(os.path.abspath(csv_path))[0] + ".CSV"


def find_hst_files(folder):
    found = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort(key=str.lower)
        for name in sorted(filenames, key=str.lower):
            if name.lower().endswith(".hst"):
                found.append(os.path.join(dirpath, name))
    return found


def expand_inputs(args):
    """Return (hst_path, root) pairs; root is used to name CSVs from trends with the same name."""
    entries = []
    for a in args:
        if os.path.isdir(a):
            entries += [(p, a) for p in find_hst_files(a)]
        elif any(ch in a for ch in "*?["):
            entries += [(p, os.path.dirname(p)) for p in sorted(glob.glob(a))]
        else:
            entries.append((a, os.path.dirname(a)))
    seen = set()
    unique = []
    for path, root in entries:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append((path, root))
    return unique


def split_patterns(text):
    return [p.strip() for line in text.splitlines() for p in line.split(",") if p.strip()]


def matches_any(path, root, patterns):
    """Match case-insensitively against the trend name, the file name and the path relative to root."""
    name = os.path.basename(path)
    rel = os.path.relpath(path, root) if root else name
    candidates = {name, os.path.splitext(name)[0], rel, os.path.splitext(rel)[0]}
    candidates = {c.lower().replace("/", "\\") for c in candidates}
    return any(fnmatch.fnmatchcase(c, p.lower().replace("/", "\\")) for c in candidates for p in patterns)


def filter_entries(entries, include, exclude):
    selected = []
    for path, root in entries:
        if include and not matches_any(path, root, include):
            continue
        if exclude and matches_any(path, root, exclude):
            continue
        selected.append((path, root))
    return selected


def csv_names(entries):
    """Map each HST to a unique CSV file name in the common export folder."""
    stems = [os.path.splitext(os.path.basename(p))[0] for p, _ in entries]
    counts = {}
    for s in stems:
        counts[s.lower()] = counts.get(s.lower(), 0) + 1
    names, used = [], set()
    for (path, root), stem in zip(entries, stems):
        name = stem
        if counts[stem.lower()] > 1:
            rel = os.path.splitext(os.path.relpath(path, root))[0]
            root_name = os.path.basename(os.path.normpath(os.path.abspath(root)))
            if root_name:
                rel = os.path.join(root_name, rel)
            name = rel.replace(os.sep, "_").replace("/", "_").replace(":", "")
        candidate, n = name, 2
        while candidate.lower() in used:
            candidate = f"{name}_{n}"
            n += 1
        used.add(candidate.lower())
        names.append(candidate + ".csv")
    return names


def ask_overwrite(csv_path, state):
    if state["mode"] in ("all", "none"):
        return state["mode"] == "all"
    while True:
        ans = input(f"File already exists: {csv_path}\nOverwrite? [y]es/[n]o/yes to [a]ll/n[o] to all/[c]ancel: ").strip().lower()
        if ans == "y":
            return True
        if ans == "n":
            return False
        if ans == "a":
            state["mode"] = "all"
            return True
        if ans == "o":
            state["mode"] = "none"
            return False
        if ans == "c":
            raise UserCancelled


DEFAULT_INI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trend_export.ini")

_TRUE = {"yes", "y", "true", "1", "on"}
_FALSE = {"no", "n", "false", "0", "off", ""}


def _ini_bool(cfg, key, ini_path, default=False):
    val = cfg.get(key, "").strip().lower()
    if val == "":
        return default
    if val in _TRUE:
        return True
    if val in _FALSE:
        return False
    raise TrendError(f"{ini_path}: invalid value for {key}: '{val}' (use yes or no)")


def _ini_number(cfg, key, ini_path):
    val = cfg.get(key, "").strip().replace(",", ".")
    if val == "":
        return None
    try:
        return float(val)
    except ValueError:
        raise TrendError(f"{ini_path}: {key} must be a number: '{val}'")


def _ini_time(cfg, key, ini_path):
    val = cfg.get(key, "").strip()
    if val == "":
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return local_to_ticks(datetime.strptime(val, fmt))
        except ValueError:
            pass
    raise TrendError(f"{ini_path}: {key} must be YYYY-MM-DD or YYYY-MM-DD HH:MM: '{val}'")


def load_checks(parser, ini_path):
    checks = Checks()
    if not parser.has_section("Checks"):
        return checks
    cfg = parser["Checks"]
    checks.skip_nan_inf = _ini_bool(cfg, "skip_nan_inf", ini_path, True)
    if "earliest" in cfg:
        checks.earliest_ticks = _ini_time(cfg, "earliest", ini_path)
    checks.latest_ticks = _ini_time(cfg, "latest", ini_path)
    checks.file_time_range = _ini_bool(cfg, "check_file_time_range", ini_path, True)
    checks.min_value = _ini_number(cfg, "min_value", ini_path)
    checks.max_value = _ini_number(cfg, "max_value", ini_path)
    checks.header_warnings = _ini_bool(cfg, "warn_on_file_header", ini_path, True)
    checks.bad_logname = cfg.get("invalid_logname", "filename").strip().lower() or "filename"
    if checks.bad_logname not in ("filename", "keep"):
        raise TrendError(f"{ini_path}: invalid_logname must be filename or keep")
    checks.skip_bad_hst_entries = _ini_bool(cfg, "skip_bad_hst_entries", ini_path, True)
    if checks.min_value is not None and checks.max_value is not None and checks.min_value > checks.max_value:
        raise TrendError(f"{ini_path}: min_value is greater than max_value")
    return checks


def load_ini(ini_path):
    """Read [Export] from the ini file. Relative paths are resolved against the ini file's folder."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(ini_path, encoding="utf-8-sig") as f:
            parser.read_file(f)
    except UnicodeDecodeError:
        with open(ini_path, encoding="cp1252") as f:
            parser.read_file(f)
    if not parser.has_section("Export"):
        raise TrendError(f"{ini_path}: section [Export] is missing")
    cfg = parser["Export"]
    base = os.path.dirname(os.path.abspath(ini_path))

    def path(p):
        p = os.path.expandvars(p.strip().strip('"'))
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))

    settings = {
        "inputs": [path(line) for line in cfg.get("hst_folder", "").splitlines() if line.strip()],
        "output_dir": path(cfg["csv_folder"]) if cfg.get("csv_folder", "").strip() else None,
        "utc": cfg.get("timezone", "local").strip().lower() == "utc",
        "keep_na_gated": _ini_bool(cfg, "include_na_gated", ini_path),
        "date_format": cfg.get("date_format", "").strip() or None,
        "cicode": path(cfg["cicode_file"]) if cfg.get("cicode_file", "").strip() else None,
        "existing": cfg.get("existing_files", "overwrite").strip().lower() or "overwrite",
        "include": split_patterns(cfg.get("include", "")),
        "exclude": split_patterns(cfg.get("exclude", "")),
        "checks": load_checks(parser, ini_path),
    }
    if (cfg.get("timezone", "local").strip().lower() or "local") not in ("local", "utc"):
        raise TrendError(f"{ini_path}: timezone must be local or utc")
    if settings["existing"] not in ("ask", "overwrite", "skip"):
        raise TrendError(f"{ini_path}: existing_files must be ask, overwrite or skip")
    return settings


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Exports Citect trends (.HST) to CSV. Settings are read from trend_export.ini "
                    "next to the script; command line arguments take precedence over the ini file.")
    p.add_argument("inputs", nargs="*", help=".HST files, folders (searched recursively) or wildcard patterns "
                                             "(default: hst_folder in the ini file)")
    p.add_argument("--ini", metavar="FILE", help="ini file other than trend_export.ini next to the script")
    p.add_argument("-o", "--output-dir", help="folder for the CSV files, event trends go to its subfolder "
                                              f"{EVENT_SUBFOLDER} (default: csv_folder in the ini file, "
                                              "otherwise export next to the script)")
    p.add_argument("--utc", action="store_true", help="write timestamps in UTC (default: local time)")
    p.add_argument("--keep-na-gated", action="store_true", help="include <NA> and <GATED> samples")
    p.add_argument("--no-checks", action="store_true",
                   help="disable all plausibility checks ([Checks] in the ini file)")
    p.add_argument("--date-format", help="strftime format for the date (default: %%Y-%%m-%%d)")
    p.add_argument("--cicode", metavar="FILE", help="generate a Cicode file with TrnImportCSV() calls")
    p.add_argument("-i", "--include", action="append", metavar="PATTERN",
                   help="export only matching trends, e.g. Tank_* (repeatable; replaces include in the ini file)")
    p.add_argument("-x", "--exclude", action="append", metavar="PATTERN",
                   help="skip matching trends (repeatable; replaces exclude in the ini file)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("-y", "--overwrite", action="store_true", help="overwrite existing CSV files without asking")
    g.add_argument("-n", "--skip-existing", action="store_true", help="skip trends whose CSV already exists")
    a = p.parse_args(argv)

    ini_path = a.ini or DEFAULT_INI
    ini = {}
    if os.path.isfile(ini_path):
        try:
            ini = load_ini(ini_path)
        except (TrendError, configparser.Error, OSError) as e:
            p.error(f"cannot read the ini file: {e}")
        print(f"Settings from {ini_path}", file=sys.stderr)
    elif a.ini:
        p.error(f"ini file does not exist: {a.ini}")

    inputs = a.inputs or ini.get("inputs") or []
    if not inputs:
        p.error("no HST folder given (set hst_folder in the ini file or give a folder on the command line)")
    output_dir = (a.output_dir or ini.get("output_dir")
                  or os.path.join(os.path.dirname(os.path.abspath(__file__)), "export"))
    use_utc = a.utc or ini.get("utc", False)
    a.keep_na_gated = a.keep_na_gated or ini.get("keep_na_gated", False)
    date_format = a.date_format or ini.get("date_format") or "%Y-%m-%d"
    a.cicode = a.cicode or ini.get("cicode")
    existing = ini.get("existing", "overwrite")

    for d in inputs:
        if not any(ch in d for ch in "*?[") and not os.path.exists(d):
            print(f"ERROR: HST folder/file does not exist: {d}", file=sys.stderr)
            return 1

    entries = expand_inputs(inputs)
    if not entries:
        print(f"ERROR: no trend files (.HST) found in: {', '.join(inputs)}", file=sys.stderr)
        return 1
    # Names are decided from all trends found, so a trend keeps its CSV name regardless of the filter
    name_by_path = dict(zip((path for path, _ in entries), csv_names(entries)))
    include = split_patterns(",".join(a.include)) if a.include else ini.get("include", [])
    exclude = split_patterns(",".join(a.exclude)) if a.exclude else ini.get("exclude", [])
    if include or exclude:
        found = len(entries)
        entries = filter_entries(entries, include, exclude)
        print(f"Filter: include={', '.join(include) or '(all)'}  exclude={', '.join(exclude) or '(none)'}"
              f" -> {len(entries)} of {found} trends selected", file=sys.stderr)
        if not entries:
            print("ERROR: no trends match the filter", file=sys.stderr)
            return 1
    hst_files = [path for path, _ in entries]
    out_names = [name_by_path[path] for path in hst_files]
    a.output_dir = output_dir
    event_dir = os.path.join(a.output_dir, EVENT_SUBFOLDER)
    os.makedirs(a.output_dir, exist_ok=True)
    print(f"{len(hst_files)} trends found, exporting to {os.path.abspath(a.output_dir)}", file=sys.stderr)

    try:
        sample_date = datetime(2000, 12, 31).strftime(date_format)
    except ValueError as e:
        p.error(f"invalid date format '{date_format}': {e}")
    if not sample_date or "," in sample_date or "\n" in sample_date:
        p.error(f"invalid date format '{date_format}': the date must be non-empty and must not contain a comma")
    if use_utc:
        print("WARNING: timestamps are written in UTC. TrnImportCSV.ci expects local time, "
              "so imported data will be shifted by the UTC offset.", file=sys.stderr)
    fmt_time = TimeFormatter(local=not use_utc, date_format=date_format)
    checks = ini.get("checks") or Checks()
    if a.no_checks:
        checks.disable_all()
        print("Plausibility checks disabled", file=sys.stderr)
    checks.finalize()
    if a.overwrite or (not a.skip_existing and existing == "overwrite"):
        mode = "all"
    elif a.skip_existing or existing == "skip":
        mode = "none"
    else:
        mode = None
    state = {"mode": mode}
    exported = []
    kept = []
    errors = 0
    with_warnings = 0
    skipped = 0

    try:
        for i, hst in enumerate(hst_files, 1):
            print(f"Trend {i}/{len(hst_files)}: {hst}", file=sys.stderr)
            if not os.path.isfile(hst):
                print(f"  ERROR: file does not exist: {hst}", file=sys.stderr)
                errors += 1
                continue
            is_event = trend_is_event(hst, checks)
            if is_event:
                os.makedirs(event_dir, exist_ok=True)
            csv_path = os.path.join(event_dir if is_event else a.output_dir, out_names[i - 1])
            if os.path.exists(csv_path):
                try:
                    if state["mode"] is None and not sys.stdin.isatty():
                        raise EOFError
                    overwrite = ask_overwrite(csv_path, state)
                except EOFError:
                    print(f"\n  ERROR: {csv_path} already exists. Use -y (overwrite) or -n (skip) "
                          "when running without a terminal.", file=sys.stderr)
                    errors += 1
                    continue
                if not overwrite:
                    print("  skipped (CSV already exists)", file=sys.stderr)
                    skipped += 1
                    kept.append((hst, csv_path))
                    continue
            try:
                n, warnings, exported_event = export_trend(hst, csv_path, not a.keep_na_gated, fmt_time, checks)
                if exported_event != bool(is_event):
                    # the first readable data file differed from the first one that passed the header checks
                    os.makedirs(event_dir, exist_ok=True)
                    moved = os.path.join(event_dir if exported_event else a.output_dir, out_names[i - 1])
                    os.replace(csv_path, moved)
                    csv_path, is_event = moved, exported_event
            except (TrendError, OSError) as e:
                print(f"  ERROR during export: {e}", file=sys.stderr)
                errors += 1
                continue
            for w in warnings:
                print(f"  WARNING: {w}", file=sys.stderr)
            if warnings:
                with_warnings += 1
            print(f"  {n} samples -> {csv_path}", file=sys.stderr)
            exported.append((cicode_csv_path(csv_path), is_event))
    except KeyboardInterrupt:
        print("\nCancelled. The partially written CSV file was removed.", file=sys.stderr)
        return 130
    except UserCancelled:
        print("Cancelled.", file=sys.stderr)
        return 130

    if a.cicode:
        # Include CSVs that were kept from an earlier run, so the file covers every selected trend
        entries_for_cicode = list(exported)
        for hst, csv_path in kept:
            is_event = trend_is_event(hst, checks)
            if is_event is None:
                print(f"WARNING: trend type of {hst} unknown, {csv_path} left out of the Cicode file",
                      file=sys.stderr)
                with_warnings += 1
            else:
                entries_for_cicode.append((cicode_csv_path(csv_path), is_event))
        write_cicode(a.cicode, entries_for_cicode)
        print(f"Cicode file written: {a.cicode} ({len(entries_for_cicode)} trends)", file=sys.stderr)

    print(f"Done: {len(exported)} exported ({with_warnings} with warnings), {skipped} skipped, "
          f"{errors} errors.", file=sys.stderr)
    return 1 if errors or with_warnings else 0


if __name__ == "__main__":
    sys.exit(main())
