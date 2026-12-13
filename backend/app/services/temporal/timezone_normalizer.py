"""Timezone-aware forensic timestamp parsing and normalization without guessing missing zones.

Rules:
1. Original timestamp strings are preserved verbatim.
2. Timestamps with unknown timezone are NEVER converted to UTC using server local time or assumed UTC.
3. Supports UTC ('Z'), explicit numeric offsets (+/-HH:MM, +/-HHMM, +/-HH'mm'), and IANA ZoneInfo zones.
4. Detects DST ambiguous (repeated) local wall times and nonexistent (skipped) spring-forward wall times.
5. Preserves date-only and lower-precision timestamps without inventing sub-day precision.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# Uniform quantization half-interval bounds (seconds) by precision:
# For uniform rounding over bin width W, max half-bound a = W / 2, and 1-sigma standard
# uncertainty (GUM Type B) is sigma = a / sqrt(3).
PRECISION_UNCERTAINTY_SECONDS: Dict[str, float] = {
    "MICROSECOND": 0.0000005,
    "MILLISECOND": 0.0005,
    "SECOND": 0.5,
    "MINUTE": 30.0,
    "HOUR": 1800.0,
    "DATE_ONLY": 43200.0,
    "MONTH_ONLY": 1339200.0,
    "YEAR_ONLY": 15768000.0,
    "MISSING_YEAR": 0.5,
    "TIME_ONLY": 0.5,
    "UNKNOWN": 0.5,
}


def quantization_half_width_to_sigma(half_width: float) -> float:
    """Convert a uniform quantization half-bound (+/- a) into its 1-sigma std dev (a / sqrt(3))."""
    return float(half_width) / (3.0 ** 0.5)


@dataclass
class ParsedTemporalResult:
    """Structured outcome of parsing and normalizing a raw forensic timestamp."""

    timestamp_raw: str
    timezone_original: Optional[str]
    timezone_status: str  # UTC, KNOWN_OFFSET, NAMED_ZONE, UNKNOWN, AMBIGUOUS_LOCAL, NONEXISTENT_LOCAL, INVALID
    timestamp_utc: Optional[datetime]
    timestamp_precision: str  # MICROSECOND, MILLISECOND, SECOND, MINUTE, HOUR, DATE_ONLY, MONTH_ONLY, YEAR_ONLY, MISSING_YEAR, UNKNOWN
    alignment_status: str  # NORMALIZED, TIMEZONE_UNKNOWN, INVALID_TIMESTAMP, REVIEW_REQUIRED
    base_uncertainty_seconds: Optional[float]
    provenance: Dict[str, Any] = field(default_factory=dict)


def as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensure a datetime loaded from SQLite UTC columns carries tzinfo=timezone.utc."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _classify_low_precision_tz_status(tz_str: Optional[str]) -> str:
    """Classify timezone knowledge independently from timestamp precision."""
    if not tz_str:
        return "UNKNOWN"
    tz_obj = _parse_offset_tz(tz_str)
    if tz_obj is not None:
        return "UTC" if tz_obj == timezone.utc else "KNOWN_OFFSET"
    try:
        ZoneInfo(tz_str)
        return "NAMED_ZONE"
    except ZoneInfoNotFoundError:
        return "INVALID"


def _parse_offset_tz(offset_str: str) -> Optional[timezone]:
    """Parse '+HH:MM', '-HH:MM', '+HHMM', '-HHMM', '+HH', or 'Z'/'UTC' into datetime.timezone."""
    s = offset_str.strip()
    if s.upper() in ("Z", "UTC", "GMT"):
        return timezone.utc

    m = re.match(r"^([+-])(\d{2}):?(\d{2})?$", s)
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    hours = int(m.group(2))
    mins = int(m.group(3) or "0")
    if hours > 23 or mins > 59:
        return None
    return timezone(sign * timedelta(hours=hours, minutes=mins))


def _resolve_named_zone_datetime(
    naive_dt: datetime,
    zone_name: str,
    precision: str,
    raw_str: str,
    fold_hint: Optional[int] = None,
) -> ParsedTemporalResult:
    """Resolve naive wall-clock datetime against an IANA ZoneInfo with DST gap/fold checks."""
    try:
        zi = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=zone_name,
            timezone_status="INVALID",
            timestamp_utc=None,
            timestamp_precision=precision,
            alignment_status="INVALID_TIMESTAMP",
            base_uncertainty_seconds=None,
            provenance={"error": f"Unknown IANA timezone '{zone_name}'."},
        )

    dt_fold0 = naive_dt.replace(tzinfo=zi, fold=0)
    dt_fold1 = naive_dt.replace(tzinfo=zi, fold=1)

    utc_fold0 = dt_fold0.astimezone(timezone.utc)
    utc_fold1 = dt_fold1.astimezone(timezone.utc)

    # 1. Detect nonexistent (skipped spring-forward) local time via round-trip check
    rt0 = utc_fold0.astimezone(zi).replace(tzinfo=None)
    rt1 = utc_fold1.astimezone(zi).replace(tzinfo=None)
    if rt0 != naive_dt and rt1 != naive_dt:
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=zone_name,
            timezone_status="NONEXISTENT_LOCAL",
            timestamp_utc=None,
            timestamp_precision=precision,
            alignment_status="INVALID_TIMESTAMP",
            base_uncertainty_seconds=None,
            provenance={
                "error": f"Local wall-clock time '{naive_dt.isoformat()}' does not exist in zone '{zone_name}' (DST spring-forward gap).",
                "iana_zone": zone_name,
            },
        )

    # 2. Detect ambiguous (repeated fall-back) local time
    if utc_fold0 != utc_fold1:
        if fold_hint in (0, 1):
            chosen = utc_fold0 if fold_hint == 0 else utc_fold1
            chosen_dt = dt_fold0 if fold_hint == 0 else dt_fold1
            offset_td = chosen_dt.utcoffset() or timedelta(0)
            total_min = int(offset_td.total_seconds() // 60)
            sign = "+" if total_min >= 0 else "-"
            hh, mm = divmod(abs(total_min), 60)
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=f"{zone_name} ({sign}{hh:02d}:{mm:02d}, fold={fold_hint})",
                timezone_status="NAMED_ZONE",
                timestamp_utc=chosen,
                timestamp_precision=precision,
                alignment_status="NORMALIZED",
                base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS.get(precision, 0.5),
                provenance={
                    "iana_zone": zone_name,
                    "dst_ambiguous": True,
                    "disambiguated_by_fold": fold_hint,
                    "resolved_offset": f"{sign}{hh:02d}:{mm:02d}",
                },
            )
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=zone_name,
            timezone_status="AMBIGUOUS_LOCAL",
            timestamp_utc=None,
            timestamp_precision=precision,
            alignment_status="REVIEW_REQUIRED",
            base_uncertainty_seconds=1800.0 + PRECISION_UNCERTAINTY_SECONDS.get(precision, 0.5),
            provenance={
                "warning": f"Local time '{naive_dt.isoformat()}' occurs twice in '{zone_name}' during DST fall-back.",
                "iana_zone": zone_name,
                "candidate_utc_fold0": utc_fold0.isoformat(),
                "candidate_utc_fold1": utc_fold1.isoformat(),
            },
        )

    offset_td = dt_fold0.utcoffset() or timedelta(0)
    total_min = int(offset_td.total_seconds() // 60)
    sign = "+" if total_min >= 0 else "-"
    hh, mm = divmod(abs(total_min), 60)

    return ParsedTemporalResult(
        timestamp_raw=raw_str,
        timezone_original=f"{zone_name} ({sign}{hh:02d}:{mm:02d})",
        timezone_status="NAMED_ZONE",
        timestamp_utc=utc_fold0,
        timestamp_precision=precision,
        alignment_status="NORMALIZED",
        base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS.get(precision, 0.5),
        provenance={
            "iana_zone": zone_name,
            "dst_active": bool(dt_fold0.dst() and dt_fold0.dst() != timedelta(0)),
            "resolved_offset": f"{sign}{hh:02d}:{mm:02d}",
        },
    )


def parse_and_normalize_timestamp(
    raw_value: Any,
    timezone_hint: Optional[str] = None,
    subsec_hint: Optional[str] = None,
    assume_utc_epoch: bool = False,
    fold_hint: Optional[int] = None,
) -> ParsedTemporalResult:
    """Parse raw timestamp string and normalize to UTC only if timezone and precision permit.

    Never defaults unknown timezones to UTC or machine local time.
    """
    if raw_value is None:
        return ParsedTemporalResult(
            timestamp_raw="",
            timezone_original=None,
            timezone_status="INVALID",
            timestamp_utc=None,
            timestamp_precision="UNKNOWN",
            alignment_status="INVALID_TIMESTAMP",
            base_uncertainty_seconds=None,
            provenance={"error": "Missing timestamp value (None)."},
        )

    raw_str = str(raw_value).strip("\x00").strip()
    if not raw_str:
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=None,
            timezone_status="INVALID",
            timestamp_utc=None,
            timestamp_precision="UNKNOWN",
            alignment_status="INVALID_TIMESTAMP",
            base_uncertainty_seconds=None,
            provenance={"error": "Empty timestamp string."},
        )

    # 1. Explicit Unix epoch (when numeric seconds or milliseconds)
    if re.match(r"^\d{9,16}(?:\.\d+)?$", raw_str):
        try:
            flt = float(raw_str)
            is_ms = flt > 1e11
            sec = flt / 1000.0 if is_ms else flt
            # Reasonable forensic range: 1970-01-01 to 2100-01-01
            if 0 <= sec <= 4102444800:
                dt_utc = datetime.fromtimestamp(sec, tz=timezone.utc)
                precision = "MILLISECOND" if (is_ms or "." in raw_str) else "SECOND"
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original="UTC",
                    timezone_status="UTC",
                    timestamp_utc=dt_utc,
                    timestamp_precision=precision,
                    alignment_status="NORMALIZED",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                    provenance={"format": "unix_epoch", "unit": "milliseconds" if is_ms else "seconds"},
                )
        except Exception:
            pass

    # 2. PDF Date format: D:YYYY[MM[DD[HH[mm[SS]]]]][Z|+HH'mm'|-HH'mm']
    if raw_str.startswith("D:") or re.match(r"^\d{14}(?:Z|[+-]\d{2}'?\d{2}'?)?$", raw_str):
        cleaned = raw_str[2:] if raw_str.startswith("D:") else raw_str
        cleaned_no_quote = cleaned.replace("'", "")
        m_pdf = re.match(
            r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Zz]|[+-]\d{2}(?::?\d{2})?)?$",
            cleaned_no_quote,
        )
        if m_pdf:
            y = int(m_pdf.group(1))
            mo = m_pdf.group(2)
            da = m_pdf.group(3)
            hr = m_pdf.group(4)
            mn = m_pdf.group(5)
            sc = m_pdf.group(6)
            tz_str = m_pdf.group(7) or timezone_hint

            # Low-precision date-only / month-only / year-only preservation (do NOT invent time)
            # Alignment status is REVIEW_REQUIRED (precision barrier), independent of timezone knowledge.
            tz_stat = _classify_low_precision_tz_status(tz_str)
            if not mo:
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=tz_str,
                    timezone_status=tz_stat,
                    timestamp_utc=None,
                    timestamp_precision="YEAR_ONLY",
                    alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["YEAR_ONLY"],
                    provenance={"format": "pdf_date", "year": y, "uncertainty_type": "max_calendar_half_bound", "note": "Preserved year-only without inventing month/day/time."},
                )
            if not da:
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=tz_str,
                    timezone_status=tz_stat,
                    timestamp_utc=None,
                    timestamp_precision="MONTH_ONLY",
                    alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["MONTH_ONLY"],
                    provenance={"format": "pdf_date", "year": y, "month": int(mo), "uncertainty_type": "max_calendar_half_bound", "note": "Preserved month-only without inventing day/time."},
                )
            if not hr:
                try:
                    datetime(y, int(mo), int(da))
                except ValueError as e:
                    return ParsedTemporalResult(
                        timestamp_raw=raw_str,
                        timezone_original=tz_str,
                        timezone_status="INVALID",
                        timestamp_utc=None,
                        timestamp_precision="DATE_ONLY",
                        alignment_status="INVALID_TIMESTAMP",
                        base_uncertainty_seconds=None,
                        provenance={"format": "pdf_date", "error": str(e)},
                    )
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=tz_str,
                    timezone_status=tz_stat,
                    timestamp_utc=None,
                    timestamp_precision="DATE_ONLY",
                    alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["DATE_ONLY"],
                    provenance={"format": "pdf_date", "date": f"{y:04d}-{int(mo):02d}-{int(da):02d}", "uncertainty_type": "max_calendar_half_bound", "note": "Date-only precision preserved; no wall-clock time invented."},
                )

            precision = "SECOND" if sc else ("MINUTE" if mn else "HOUR")
            try:
                naive_dt = datetime(y, int(mo), int(da), int(hr), int(mn or 0), int(sc or 0))
            except ValueError as e:
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=tz_str,
                    timezone_status="INVALID",
                    timestamp_utc=None,
                    timestamp_precision=precision,
                    alignment_status="INVALID_TIMESTAMP",
                    base_uncertainty_seconds=None,
                    provenance={"format": "pdf_date", "error": str(e)},
                )

            if not tz_str:
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=None,
                    timezone_status="UNKNOWN",
                    timestamp_utc=None,
                    timestamp_precision=precision,
                    alignment_status="TIMEZONE_UNKNOWN",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                    provenance={"format": "pdf_date", "parsed_local": naive_dt.isoformat(), "note": "No timezone present in PDF date."},
                )

            tz_obj = _parse_offset_tz(tz_str)
            if tz_obj is not None:
                dt_utc = naive_dt.replace(tzinfo=tz_obj).astimezone(timezone.utc)
                return ParsedTemporalResult(
                    timestamp_raw=raw_str,
                    timezone_original=tz_str,
                    timezone_status="UTC" if tz_obj == timezone.utc else "KNOWN_OFFSET",
                    timestamp_utc=dt_utc,
                    timestamp_precision=precision,
                    alignment_status="NORMALIZED",
                    base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                    provenance={"format": "pdf_date", "original_offset": tz_str},
                )
            return _resolve_named_zone_datetime(naive_dt, tz_str, precision, raw_str, fold_hint=fold_hint)

    # 3. Apache Common Log Format: DD/Mon/YYYY:HH:MM:SS +HHMM
    m_apache = re.match(
        r"^\[?(\d{2})/([A-Za-z]{3})/(\d{4}):(\d{2}):(\d{2}):(\d{2})(?:\s+([+-]\d{4}|Z))?\]?$",
        raw_str,
    )
    if m_apache:
        day, mon_s, year, hh, mm, ss, tz_str = m_apache.groups()
        mon = MONTH_MAP.get(mon_s.lower())
        tz_eff = tz_str or timezone_hint
        if not mon:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision="SECOND",
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "apache_clf", "error": f"Invalid month '{mon_s}'"},
            )
        try:
            naive_dt = datetime(int(year), mon, int(day), int(hh), int(mm), int(ss))
        except ValueError as e:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision="SECOND",
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "apache_clf", "error": str(e)},
            )
        if not tz_eff:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=None,
                timezone_status="UNKNOWN",
                timestamp_utc=None,
                timestamp_precision="SECOND",
                alignment_status="TIMEZONE_UNKNOWN",
                base_uncertainty_seconds=0.5,
                provenance={"format": "apache_clf", "parsed_local": naive_dt.isoformat()},
            )
        tz_obj = _parse_offset_tz(tz_eff)
        if tz_obj is not None:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="UTC" if tz_obj == timezone.utc else "KNOWN_OFFSET",
                timestamp_utc=naive_dt.replace(tzinfo=tz_obj).astimezone(timezone.utc),
                timestamp_precision="SECOND",
                alignment_status="NORMALIZED",
                base_uncertainty_seconds=0.5,
                provenance={"format": "apache_clf", "original_offset": tz_eff},
            )
        return _resolve_named_zone_datetime(naive_dt, tz_eff, "SECOND", raw_str, fold_hint=fold_hint)

    # 4. Syslog timestamp (missing year & timezone): e.g. 'Oct 11 22:14:15'
    m_sys = re.match(r"^([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})$", raw_str)
    if m_sys:
        mon_s, day, hh, mm, ss = m_sys.groups()
        mon = MONTH_MAP.get(mon_s.lower())
        if not mon or int(day) < 1 or int(day) > 31 or int(hh) > 23 or int(mm) > 59 or int(ss) > 59:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=None,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision="MISSING_YEAR",
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "syslog", "error": "Invalid syslog calendar/time component."},
            )
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=None,
            timezone_status="UNKNOWN",
            timestamp_utc=None,
            timestamp_precision="MISSING_YEAR",
            alignment_status="TIMEZONE_UNKNOWN",
            base_uncertainty_seconds=None,
            provenance={
                "format": "syslog",
                "month": mon,
                "day": int(day),
                "time": f"{hh}:{mm}:{ss}",
                "note": "Syslog omits both year and timezone; neither server year nor server timezone was assumed.",
            },
        )

    # 5. EXIF format: YYYY:MM:DD HH:MM:SS[±HH:MM] (+ optional subsec_hint)
    m_exif = re.match(
        r"^(\d{4}):(\d{2}):(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?([Zz]|[+-]\d{2}:?\d{2})?$",
        raw_str,
    )
    if m_exif:
        y, mo, da, hh, mm, ss, frac, embedded_tz = m_exif.groups()
        sub = frac or (subsec_hint if (subsec_hint and subsec_hint.isdigit()) else None)
        micro = int((sub + "000000")[:6]) if sub else 0
        precision = "MICROSECOND" if (sub and len(sub) > 3) else ("MILLISECOND" if sub else "SECOND")
        tz_eff = embedded_tz or timezone_hint
        try:
            naive_dt = datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss), micro)
        except ValueError as e:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision=precision,
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "exif", "error": str(e)},
            )
        if not tz_eff:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=None,
                timezone_status="UNKNOWN",
                timestamp_utc=None,
                timestamp_precision=precision,
                alignment_status="TIMEZONE_UNKNOWN",
                base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                provenance={"format": "exif", "parsed_local": naive_dt.isoformat(), "note": "EXIF lacks OffsetTime tag; timezone unknown."},
            )
        tz_obj = _parse_offset_tz(tz_eff)
        if tz_obj is not None:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="UTC" if tz_obj == timezone.utc else "KNOWN_OFFSET",
                timestamp_utc=naive_dt.replace(tzinfo=tz_obj).astimezone(timezone.utc),
                timestamp_precision=precision,
                alignment_status="NORMALIZED",
                base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                provenance={"format": "exif", "original_offset": tz_eff},
            )
        return _resolve_named_zone_datetime(naive_dt, tz_eff, precision, raw_str, fold_hint=fold_hint)

    # 6. Date-only ISO: YYYY-MM-DD (or YYYY-MM / YYYY) + Time-only (HH:MM:SS)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_str):
        tz_stat = _classify_low_precision_tz_status(timezone_hint)
        try:
            y, mo, da = map(int, raw_str.split("-"))
            datetime(y, mo, da)
        except ValueError as e:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=timezone_hint,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision="DATE_ONLY",
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "iso_date_only", "error": str(e)},
            )
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original=timezone_hint,
            timezone_status=tz_stat,
            timestamp_utc=None,
            timestamp_precision="DATE_ONLY",
            alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
            base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["DATE_ONLY"],
            provenance={
                "format": "iso_date_only",
                "date": raw_str,
                "uncertainty_type": "max_calendar_half_bound",
                "note": "Date-only precision preserved without inventing wall-clock time; insufficient precision for UTC instant alignment.",
            },
        )

    if re.match(r"^\d{4}-\d{2}$", raw_str):
        tz_stat = _classify_low_precision_tz_status(timezone_hint)
        y, mo = map(int, raw_str.split("-"))
        if not (1 <= mo <= 12):
            return ParsedTemporalResult(
                timestamp_raw=raw_str, timezone_original=timezone_hint, timezone_status="INVALID",
                timestamp_utc=None, timestamp_precision="MONTH_ONLY", alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None, provenance={"format": "iso_month_only", "error": "Invalid month"},
            )
        return ParsedTemporalResult(
            timestamp_raw=raw_str, timezone_original=timezone_hint, timezone_status=tz_stat,
            timestamp_utc=None, timestamp_precision="MONTH_ONLY",
            alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
            base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["MONTH_ONLY"],
            provenance={"format": "iso_month_only", "uncertainty_type": "max_calendar_half_bound", "note": "Month-only precision preserved."},
        )

    if re.match(r"^\d{4}$", raw_str):
        tz_stat = _classify_low_precision_tz_status(timezone_hint)
        return ParsedTemporalResult(
            timestamp_raw=raw_str, timezone_original=timezone_hint, timezone_status=tz_stat,
            timestamp_utc=None, timestamp_precision="YEAR_ONLY",
            alignment_status="INVALID_TIMESTAMP" if tz_stat == "INVALID" else "REVIEW_REQUIRED",
            base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["YEAR_ONLY"],
            provenance={"format": "iso_year_only", "uncertainty_type": "max_calendar_half_bound", "note": "Year-only precision preserved."},
        )

    if re.match(r"^\d{2}:\d{2}:\d{2}(?:\.\d+)?[Zz]?$", raw_str):
        tz_stat = "UTC" if raw_str.upper().endswith("Z") else _classify_low_precision_tz_status(timezone_hint)
        return ParsedTemporalResult(
            timestamp_raw=raw_str,
            timezone_original="UTC" if raw_str.upper().endswith("Z") else timezone_hint,
            timezone_status=tz_stat,
            timestamp_utc=None,
            timestamp_precision="TIME_ONLY",
            alignment_status="REVIEW_REQUIRED",
            base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS["TIME_ONLY"],
            provenance={"format": "time_only", "uncertainty_type": "quantization_half_width", "note": "Time-of-day lacks calendar date; cannot resolve UTC instant."},
        )

    # 7. Standard ISO 8601 datetime (with optional space separator, fractional seconds, offset, or [ZoneInfo])
    # Also supports optional trailing IANA zone like '2026-11-01 01:30:00 [America/New_York]'
    m_iana_suffix = re.match(r"^(.+?)\s*\[([A-Za-z_]+/[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)?)\]$", raw_str)
    iso_candidate = m_iana_suffix.group(1).strip() if m_iana_suffix else raw_str
    effective_zone_hint = m_iana_suffix.group(2) if m_iana_suffix else timezone_hint

    m_iso = re.match(
        r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?([Zz]|[+-]\d{2}:?\d{2})?$",
        iso_candidate,
    )
    if m_iso:
        y, mo, da, hh, mm, ss, frac, embedded_tz = m_iso.groups()
        sub = frac or (subsec_hint if (subsec_hint and subsec_hint.isdigit()) else None)
        micro = int((sub + "000000")[:6]) if sub else 0
        precision = (
            "MICROSECOND" if (sub and len(sub) > 3)
            else ("MILLISECOND" if sub else ("SECOND" if ss is not None else "MINUTE"))
        )
        try:
            naive_dt = datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss or 0), micro)
        except ValueError as e:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=embedded_tz or effective_zone_hint,
                timezone_status="INVALID",
                timestamp_utc=None,
                timestamp_precision=precision,
                alignment_status="INVALID_TIMESTAMP",
                base_uncertainty_seconds=None,
                provenance={"format": "iso8601", "error": str(e)},
            )

        tz_eff = embedded_tz or effective_zone_hint
        if not tz_eff:
            if assume_utc_epoch:
                return ParsedTemporalResult(
                    timestamp_raw=raw_str, timezone_original="UTC (assumed)", timezone_status="UTC",
                    timestamp_utc=naive_dt.replace(tzinfo=timezone.utc), timestamp_precision=precision,
                    alignment_status="NORMALIZED", base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                    provenance={"format": "iso8601"},
                )
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=None,
                timezone_status="UNKNOWN",
                timestamp_utc=None,
                timestamp_precision=precision,
                alignment_status="TIMEZONE_UNKNOWN",
                base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                provenance={"format": "iso8601", "parsed_local": naive_dt.isoformat(), "note": "No timezone offset supplied; UTC conversion withheld."},
            )

        tz_obj = _parse_offset_tz(tz_eff)
        if tz_obj is not None:
            return ParsedTemporalResult(
                timestamp_raw=raw_str,
                timezone_original=tz_eff,
                timezone_status="UTC" if tz_obj == timezone.utc else "KNOWN_OFFSET",
                timestamp_utc=naive_dt.replace(tzinfo=tz_obj).astimezone(timezone.utc),
                timestamp_precision=precision,
                alignment_status="NORMALIZED",
                base_uncertainty_seconds=PRECISION_UNCERTAINTY_SECONDS[precision],
                provenance={"format": "iso8601", "original_offset": tz_eff},
            )
        return _resolve_named_zone_datetime(naive_dt, tz_eff, precision, raw_str, fold_hint=fold_hint)

    # 8. Unparseable / Malformed timestamp string
    return ParsedTemporalResult(
        timestamp_raw=raw_str,
        timezone_original=timezone_hint,
        timezone_status="INVALID",
        timestamp_utc=None,
        timestamp_precision="UNKNOWN",
        alignment_status="INVALID_TIMESTAMP",
        base_uncertainty_seconds=None,
        provenance={"error": f"Unrecognized or malformed timestamp syntax: '{raw_str}'"},
    )
