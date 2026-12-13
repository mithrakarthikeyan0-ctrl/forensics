"""Log feature extractor for forensic assets (LOG, CSV, JSON, NDJSON).

Extracts:
- Parsed structured log events.
- Identified timestamps, event descriptions, and source/device identifiers.
- Preservation of original values and raw representations.
- Resilient parsing handling malformed rows and mixed timestamp formats.
"""

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Common timestamp regex patterns
ISO_TIMESTAMP_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
)
SYSLOG_TIMESTAMP_RE = re.compile(
    r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\b"
)
APACHE_TIMESTAMP_RE = re.compile(
    r"\[(\d{2}/(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)/\d{4}:\d{2}:\d{2}:\d{2}\s+[+-]\d{4})\]"
)
BRACKET_DATE_RE = re.compile(
    r"\[(\d{4}-\d{2}-\d{2}[\sT]\d{2}:\d{2}:\d{2}(?:\.\d+)?)\]"
)

# Common key names for field detection in JSON / CSV
TIMESTAMP_KEYS = {
    "timestamp", "@timestamp", "time", "datetime", "date", "created_at",
    "event_time", "ts", "log_time", "event_timestamp"
}
EVENT_KEYS = {
    "message", "event", "description", "log", "msg", "action", "activity",
    "details", "text", "summary", "alert", "error_message", "payload"
}
SOURCE_KEYS = {
    "source", "device", "host", "hostname", "ip", "source_ip", "client_ip",
    "user", "username", "node", "device_id", "src_ip", "server", "origin"
}


def _normalize_timestamp(raw_val: Any) -> Optional[str]:
    """Attempt to normalize diverse timestamp representations into standard ISO 8601 string."""
    if raw_val is None:
        return None

    val_str = str(raw_val).strip()
    if not val_str:
        return None

    # Check for Unix epoch (seconds or milliseconds)
    if val_str.isdigit() or (val_str.replace(".", "", 1).isdigit() and len(val_str) >= 10):
        try:
            flt = float(val_str)
            if flt > 1e11:  # Milliseconds
                flt = flt / 1000.0
            return datetime.utcfromtimestamp(flt).isoformat() + "Z"
        except Exception:
            pass

    # Match ISO 8601
    m_iso = ISO_TIMESTAMP_RE.search(val_str)
    if m_iso:
        s = m_iso.group(1).replace(" ", "T")
        return s

    # Match bracket date
    m_br = BRACKET_DATE_RE.search(val_str)
    if m_br:
        return m_br.group(1).replace(" ", "T")

    # Match syslog
    m_sys = SYSLOG_TIMESTAMP_RE.search(val_str)
    if m_sys:
        return m_sys.group(1)

    # Return original string if clean format cannot be parsed
    return val_str


def _find_matching_key(keys: List[str], target_set: set) -> Optional[str]:
    """Find first key in candidate list that matches target key set."""
    for k in keys:
        clean = k.lower().replace("_", "").replace("-", "").replace(" ", "")
        for t in target_set:
            if clean == t.replace("_", ""):
                return k
    return None


def parse_json_logs(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Parse JSON or NDJSON structured logs."""
    warnings: List[str] = []
    records: List[Dict[str, Any]] = []

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            raw_content = f.read()

        # Try standard JSON parsing
        data = None
        try:
            data = json.loads(raw_content)
        except Exception:
            # Fall back to line-delimited JSON (NDJSON)
            lines = raw_content.splitlines()
            parsed_lines = []
            for line_idx, line in enumerate(lines, start=1):
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    obj = json.loads(line_str)
                    if isinstance(obj, dict):
                        parsed_lines.append(obj)
                except Exception as e:
                    warnings.append(f"Malformed JSON on line {line_idx}: {e}")
            if parsed_lines:
                data = parsed_lines

        if data is None:
            warnings.append("Could not parse file as JSON or NDJSON.")
            return {"parsed_records": [], "total_records": 0}, warnings

        raw_list = data if isinstance(data, list) else [data]

        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                continue

            keys = list(item.keys())
            ts_key = _find_matching_key(keys, TIMESTAMP_KEYS)
            ev_key = _find_matching_key(keys, EVENT_KEYS)
            src_key = _find_matching_key(keys, SOURCE_KEYS)

            raw_ts = item.get(ts_key) if ts_key else None
            raw_ev = item.get(ev_key) if ev_key else None
            raw_src = item.get(src_key) if src_key else None

            # Fallback for event: if no event key, take entire string representation or first 2 items
            if not raw_ev:
                raw_ev = ", ".join(f"{k}={v}" for k, v in list(item.items())[:3])

            records.append({
                "record_index": idx,
                "timestamp_original": raw_ts,
                "timestamp_normalized": _normalize_timestamp(raw_ts),
                "event": str(raw_ev) if raw_ev is not None else "Unspecified Event",
                "source": str(raw_src) if raw_src is not None else None,
                "raw_record": item,
            })

    except Exception as e:
        warnings.append(f"Unexpected error parsing JSON log: {e}")

    return {
        "parsed_records": records[:200],  # Store up to 200 parsed records for storage efficiency
        "total_records": len(records),
        "log_format": "JSON",
    }, warnings


def parse_csv_logs(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Parse CSV structured log records."""
    warnings: List[str] = []
    records: List[Dict[str, Any]] = []
    malformed_rows = 0

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = [line for line in f if line.strip()]

        if not lines:
            warnings.append("CSV file is empty.")
            return {"parsed_records": [], "total_records": 0, "malformed_rows": 0}, warnings

        # Sniff delimiter
        delim = ","
        try:
            sniffer = csv.Sniffer()
            dialect = sniffer.sniff("\n".join(lines[:10]))
            delim = dialect.delimiter
        except Exception:
            if "\t" in lines[0]:
                delim = "\t"
            elif ";" in lines[0]:
                delim = ";"

        reader = csv.DictReader(lines, delimiter=delim)
        fieldnames = reader.fieldnames or []

        ts_col = _find_matching_key(fieldnames, TIMESTAMP_KEYS)
        ev_col = _find_matching_key(fieldnames, EVENT_KEYS)
        src_col = _find_matching_key(fieldnames, SOURCE_KEYS)

        for idx, row in enumerate(reader):
            # Check for None keys (indicates row had more columns than header)
            if None in row:
                malformed_rows += 1
                warnings.append(f"Row {idx + 1} has more fields than header columns.")

            raw_ts = row.get(ts_col) if ts_col else None
            raw_ev = row.get(ev_col) if ev_col else None
            raw_src = row.get(src_col) if src_col else None

            if not raw_ev:
                raw_ev = ", ".join(f"{k}={v}" for k, v in list(row.items())[:3] if k)

            records.append({
                "record_index": idx,
                "timestamp_original": raw_ts,
                "timestamp_normalized": _normalize_timestamp(raw_ts),
                "event": str(raw_ev) if raw_ev is not None else "Unspecified Event",
                "source": str(raw_src) if raw_src is not None else None,
                "raw_record": row,
            })

    except Exception as e:
        warnings.append(f"Unexpected error parsing CSV log: {e}")

    return {
        "parsed_records": records[:200],
        "total_records": len(records),
        "malformed_rows": malformed_rows,
        "log_format": "CSV",
    }, warnings


def parse_plaintext_logs(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Parse unstructured plain text line-by-line logs with regex matching."""
    warnings: List[str] = []
    records: List[Dict[str, Any]] = []
    unstructured_lines = 0

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = [line.rstrip("\r\n") for line in f if line.strip()]

        for idx, line in enumerate(lines):
            raw_ts = None
            norm_ts = None
            event_text = line
            source = None

            # Try matching timestamps at start of line
            # 1. ISO date
            m_iso = ISO_TIMESTAMP_RE.search(line)
            if m_iso and m_iso.start() < 20:
                raw_ts = m_iso.group(1)
                norm_ts = _normalize_timestamp(raw_ts)
                event_text = line[m_iso.end():].lstrip(" -:[]")

            # 2. Bracket date
            elif BRACKET_DATE_RE.search(line):
                m_br = BRACKET_DATE_RE.search(line)
                if m_br and m_br.start() < 10:
                    raw_ts = m_br.group(1)
                    norm_ts = _normalize_timestamp(raw_ts)
                    event_text = line[m_br.end():].lstrip(" -:[]")

            # 3. Syslog date
            elif SYSLOG_TIMESTAMP_RE.search(line):
                m_sys = SYSLOG_TIMESTAMP_RE.search(line)
                if m_sys and m_sys.start() == 0:
                    raw_ts = m_sys.group(1)
                    norm_ts = raw_ts
                    event_text = line[m_sys.end():].lstrip(" -:[]")

            # Identify source/device (e.g., hostnames or IPs or bracketed tags)
            m_ip = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line)
            if m_ip:
                source = m_ip.group(0)
            else:
                m_tag = re.search(r"\[([a-zA-Z0-9_\-\.]{3,30})\]", line)
                if m_tag and m_tag.group(1) != raw_ts:
                    source = m_tag.group(1)

            if not raw_ts:
                unstructured_lines += 1

            records.append({
                "record_index": idx,
                "timestamp_original": raw_ts,
                "timestamp_normalized": norm_ts,
                "event": event_text.strip() or line,
                "source": source,
                "raw_record": line,
            })

    except Exception as e:
        warnings.append(f"Unexpected error parsing plain text log: {e}")

    return {
        "parsed_records": records[:200],
        "total_records": len(records),
        "unstructured_lines": unstructured_lines,
        "log_format": "PLAIN_TEXT",
    }, warnings


def extract_log_features(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Extract structured forensic timeline records and identifiers from log assets."""
    features: Dict[str, Any] = {
        "format": file_path.suffix.lstrip(".").upper(),
        "file_size_bytes": 0,
        "total_records": 0,
        "parsed_records": [],
        "identified_sources": [],
        "temporal_range": {
            "earliest_timestamp": None,
            "latest_timestamp": None,
        },
        "statistics": {
            "records_with_timestamp": 0,
            "records_with_source": 0,
            "malformed_or_unstructured": 0,
        },
    }
    warnings: List[str] = []

    if not file_path.exists():
        return features, [f"Log file does not exist: {file_path}"]

    try:
        stat = file_path.stat()
        features["file_size_bytes"] = stat.st_size
        if stat.st_size == 0:
            return features, ["Log file is empty (0 bytes)."]

        ext = file_path.suffix.lower()

        if ext == ".json":
            res, parse_warnings = parse_json_logs(file_path)
        elif ext == ".csv":
            res, parse_warnings = parse_csv_logs(file_path)
        else:  # .log or other plain text log
            res, parse_warnings = parse_plaintext_logs(file_path)

        warnings.extend(parse_warnings)

        records = res.get("parsed_records", [])
        features["parsed_records"] = records
        features["total_records"] = res.get("total_records", len(records))

        # Gather sources and timestamps
        sources = set()
        timestamps = []

        records_with_ts = 0
        records_with_src = 0

        for r in records:
            src = r.get("source")
            if src:
                sources.add(src)
                records_with_src += 1

            ts = r.get("timestamp_normalized") or r.get("timestamp_original")
            if ts:
                timestamps.append(str(ts))
                records_with_ts += 1

        features["identified_sources"] = sorted(list(sources))
        if timestamps:
            features["temporal_range"]["earliest_timestamp"] = min(timestamps)
            features["temporal_range"]["latest_timestamp"] = max(timestamps)

        features["statistics"]["records_with_timestamp"] = records_with_ts
        features["statistics"]["records_with_source"] = records_with_src
        features["statistics"]["malformed_or_unstructured"] = (
            res.get("malformed_rows", 0) + res.get("unstructured_lines", 0)
        )

        if not records and not warnings:
            warnings.append("Log file contained no recognizable records.")

    except Exception as e:
        warnings.append(f"Unexpected error during log extraction: {str(e)}")

    return features, warnings
