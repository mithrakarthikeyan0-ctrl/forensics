"""Modular temporal extraction service across IMAGE, DOCUMENT, and LOG forensic assets.

Extracts raw timestamp observations with source provenance without mutating source files
or inventing missing timezones or sub-day precision.
"""

import csv
import io
import json
import logging
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.evidence import Evidence
from app.models.processing_log import ProcessingLog
from app.models.temporal import TemporalObservation
from app.services.extractors.document_extractor import (
    MAX_DOCX_UNCOMPRESSED_ENTRY_SIZE_BYTES,
    _is_safe_xml,
    _safe_read_zip_entry,
    extract_pdf_document,
    extract_txt_document,
)
from app.services.extractors.image_extractor import extract_image_features
from app.services.extractors.log_extractor import (
    APACHE_TIMESTAMP_RE,
    BRACKET_DATE_RE,
    EVENT_KEYS,
    ISO_TIMESTAMP_RE,
    SOURCE_KEYS,
    SYSLOG_TIMESTAMP_RE,
    TIMESTAMP_KEYS,
    _find_matching_key,
)
from app.services.feature_extraction import get_evidence_file_path
from app.services.temporal.timezone_normalizer import (
    ParsedTemporalResult,
    parse_and_normalize_timestamp,
)

logger = logging.getLogger(__name__)

# Strict inline contextual timestamp pattern: requires explicit forensic label before timestamp
CONTEXTUAL_TEXT_TS_RE = re.compile(
    r"(?i)\b(?:incident\s*(?:time|timestamp|date)|event\s*(?:time|timestamp)|"
    r"reported\s*(?:at|time|timestamp)|logged\s*(?:at|time)|occurred\s*(?:at|on)|"
    r"timestamp|capture\s*time)\s*[:=]\s*"
    r"(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)"
)

# Standalone strict full ISO-8601 with explicit timezone indicator (never bare prose dates)
EXPLICIT_TZ_ISO_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2}))\b"
)


def _build_observation_payload(
    evidence: Evidence,
    record_index: int,
    timestamp_raw: str,
    timestamp_type: str,
    source_field: str,
    source_identifier: Optional[str],
    event_description: Optional[str],
    parsed: ParsedTemporalResult,
    extraction_method: str,
    confidence_score: float,
) -> Dict[str, Any]:
    """Assemble standardized TemporalObservation field values from ParsedTemporalResult."""
    initial_status = parsed.alignment_status
    aligned_utc = parsed.timestamp_utc if initial_status == "NORMALIZED" else None
    uncertainty = parsed.base_uncertainty_seconds

    return {
        "evidence_id": evidence.id,
        "case_id": evidence.case_id,
        "record_index": record_index,
        "timestamp_raw": timestamp_raw,
        "timestamp_type": timestamp_type,
        "source_field": source_field,
        "source_identifier": source_identifier,
        "event_description": event_description,
        "timezone_original": parsed.timezone_original,
        "timezone_status": parsed.timezone_status,
        "timestamp_utc": parsed.timestamp_utc,
        "timestamp_precision": parsed.timestamp_precision,
        "clock_offset_seconds": None,
        "clock_drift_rate": None,
        "uncertainty_seconds": uncertainty,
        "aligned_timestamp_utc": aligned_utc,
        "alignment_status": initial_status,
        "extraction_method": extraction_method,
        "confidence_score": confidence_score,
        "reliability_metadata": {
            "normalization": parsed.provenance,
            "explanation": (
                "Normalized directly to UTC using explicit timezone metadata."
                if initial_status == "NORMALIZED"
                else (
                    "Timezone unknown or ambiguous; UTC normalization withheld to avoid fabrication."
                    if initial_status in ("TIMEZONE_UNKNOWN", "REVIEW_REQUIRED")
                    else "Timestamp syntax or calendar value invalid."
                )
            ),
        },
        "alignment_history": [],
    }


def _extract_image_candidates(evidence: Evidence, file_path: Path) -> List[Dict[str, Any]]:
    """Extract temporal candidates from EXIF and GPS headers of an image file."""
    candidates: List[Dict[str, Any]] = []
    features, _ = extract_image_features(file_path)
    temporal = features.get("temporal") or {}
    camera = features.get("camera") or {}
    gps = features.get("gps") or {}

    camera_label_parts = [camera.get("make"), camera.get("model")]
    camera_label = " ".join(str(p).strip() for p in camera_label_parts if p).strip()
    if evidence.source_device and camera_label:
        source_id = f"{camera_label} [{evidence.source_device}]"
        device_scope = "exact_source_device"
    elif evidence.source_device:
        source_id = evidence.source_device
        device_scope = "exact_source_device"
    elif camera_label:
        source_id = camera_label
        device_scope = "camera_model_only"
    else:
        source_id = evidence.original_filename
        device_scope = "evidence_file_only"

    exif_fields = [
        ("capture_date", "offset_time_original", "subsec_time_original", "capture_time", "EXIF:DateTimeOriginal", "Camera shutter capture timestamp"),
        ("digitized_date", "offset_time_digitized", "subsec_time_digitized", "digitized_time", "EXIF:DateTimeDigitized", "Image digitization timestamp"),
        ("modify_date", "offset_time", "subsec_time", "modify_time", "EXIF:DateTime", "EXIF file modification timestamp"),
    ]

    rec_idx = 0
    for date_key, offset_key, subsec_key, ts_type, src_field, desc in exif_fields:
        raw_val = temporal.get(date_key)
        if raw_val:
            tz_hint = temporal.get(offset_key)
            subsec_hint = temporal.get(subsec_key)
            parsed = parse_and_normalize_timestamp(
                raw_val,
                timezone_hint=tz_hint,
                subsec_hint=subsec_hint,
            )
            c_payload = _build_observation_payload(
                evidence=evidence,
                record_index=rec_idx,
                timestamp_raw=str(raw_val),
                timestamp_type=ts_type,
                source_field=src_field,
                source_identifier=source_id,
                event_description=desc,
                parsed=parsed,
                extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                confidence_score=0.95 if parsed.timestamp_utc else 0.75,
            )
            c_payload["reliability_metadata"]["device_scope_granularity"] = device_scope
            candidates.append(c_payload)
            rec_idx += 1

    # EXIF GPS timestamp (preserve complete UTC fix OR incomplete time-only / date-only safely)
    gps_dt_raw = gps.get("gps_datetime_utc")
    gps_time_only = gps.get("gps_timestamp")
    gps_date_only = gps.get("gps_datestamp")
    if gps_dt_raw:
        parsed_gps = parse_and_normalize_timestamp(gps_dt_raw)
        candidates.append(
            _build_observation_payload(
                evidence=evidence,
                record_index=rec_idx,
                timestamp_raw=str(gps_dt_raw),
                timestamp_type="gps_time",
                source_field="EXIF:GPSTimeStamp",
                source_identifier=f"{source_id} (GPS)",
                event_description="EXIF GPS satellite UTC fix timestamp",
                parsed=parsed_gps,
                extraction_method="normalized" if parsed_gps.alignment_status == "NORMALIZED" else "extracted",
                confidence_score=0.90,
            )
        )
    elif gps_time_only:
        parsed_gps_t = parse_and_normalize_timestamp(f"{gps_time_only}Z")
        candidates.append(
            _build_observation_payload(
                evidence=evidence,
                record_index=rec_idx,
                timestamp_raw=str(gps_time_only),
                timestamp_type="gps_time",
                source_field="EXIF:GPSTimeStamp",
                source_identifier=f"{source_id} (GPS)",
                event_description="Incomplete EXIF GPSTimeStamp (missing GPSDateStamp)",
                parsed=parsed_gps_t,
                extraction_method="extracted",
                confidence_score=0.50,
            )
        )
    elif gps_date_only:
        parsed_gps_d = parse_and_normalize_timestamp(gps_date_only.replace(":", "-"), timezone_hint="Z")
        candidates.append(
            _build_observation_payload(
                evidence=evidence,
                record_index=rec_idx,
                timestamp_raw=str(gps_date_only),
                timestamp_type="gps_time",
                source_field="EXIF:GPSDateStamp",
                source_identifier=f"{source_id} (GPS)",
                event_description="Incomplete EXIF GPSDateStamp (missing GPSTimeStamp)",
                parsed=parsed_gps_d,
                extraction_method="extracted",
                confidence_score=0.50,
            )
        )

    return candidates


def _extract_raw_pdf_dates(file_path: Path) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Read raw PDF Info dictionary CreationDate and ModDate without padding partial precision."""
    creation_raw = None
    mod_raw = None
    author = None
    try:
        raw_data = file_path.read_bytes()
        for key, field_name in ((b"CreationDate", "c"), (b"ModDate", "m"), (b"Author", "a")):
            match = re.search(rb"/" + key + rb"\s*\((.*?)\)", raw_data)
            if match:
                val = match.group(1).decode("latin-1", errors="ignore").strip()
                if field_name == "c":
                    creation_raw = val
                elif field_name == "m":
                    mod_raw = val
                else:
                    author = val
    except Exception:
        pass
    return creation_raw, mod_raw, author


def _extract_docx_core_dates(file_path: Path) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Read DOCX docProps/core.xml created/modified/creator safely."""
    created_raw = None
    modified_raw = None
    author = None
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            if "docProps/core.xml" in zf.namelist():
                core_xml, err = _safe_read_zip_entry(
                    zf, "docProps/core.xml", max_size=MAX_DOCX_UNCOMPRESSED_ENTRY_SIZE_BYTES
                )
                if not err and core_xml:
                    safe, _ = _is_safe_xml(core_xml)
                    if safe:
                        root = ET.fromstring(core_xml)
                        for elem in root.iter():
                            tag = elem.tag.split("}")[-1].lower()
                            if elem.text:
                                val = elem.text.strip()
                                if tag == "created":
                                    created_raw = val
                                elif tag == "modified":
                                    modified_raw = val
                                elif tag == "creator":
                                    author = val
    except Exception:
        pass
    return created_raw, modified_raw, author


def _extract_document_candidates(evidence: Evidence, file_path: Path) -> List[Dict[str, Any]]:
    """Extract metadata timestamps and strictly contextualized inline timestamps from documents."""
    candidates: List[Dict[str, Any]] = []
    ext = file_path.suffix.lower()
    text_content = ""
    source_id = evidence.source_device or evidence.original_filename
    rec_idx = 0

    if ext == ".pdf":
        c_raw, m_raw, author = _extract_raw_pdf_dates(file_path)
        if author:
            source_id = f"{evidence.original_filename} ({author})"
        pdf_doc, _ = extract_pdf_document(file_path)
        text_content = pdf_doc.get("text_content", "")

        for raw_val, ts_type, src_field, desc in (
            (c_raw, "creation_time", "PDF:CreationDate", "PDF document creation metadata"),
            (m_raw, "modification_time", "PDF:ModDate", "PDF document modification metadata"),
        ):
            if raw_val:
                parsed = parse_and_normalize_timestamp(raw_val)
                candidates.append(
                    _build_observation_payload(
                        evidence=evidence,
                        record_index=rec_idx,
                        timestamp_raw=raw_val,
                        timestamp_type=ts_type,
                        source_field=src_field,
                        source_identifier=source_id,
                        event_description=desc,
                        parsed=parsed,
                        extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                        confidence_score=0.90 if parsed.timestamp_utc else 0.70,
                    )
                )
                rec_idx += 1

    elif ext == ".docx":
        c_raw, m_raw, author = _extract_docx_core_dates(file_path)
        if author:
            source_id = f"{evidence.original_filename} ({author})"
        from app.services.extractors.document_extractor import extract_docx_document
        docx_doc, _ = extract_docx_document(file_path)
        text_content = docx_doc.get("text_content", "")

        for raw_val, ts_type, src_field, desc in (
            (c_raw, "creation_time", "DOCX:core.created", "DOCX OpenXML core creation timestamp"),
            (m_raw, "modification_time", "DOCX:core.modified", "DOCX OpenXML core modification timestamp"),
        ):
            if raw_val:
                parsed = parse_and_normalize_timestamp(raw_val)
                candidates.append(
                    _build_observation_payload(
                        evidence=evidence,
                        record_index=rec_idx,
                        timestamp_raw=raw_val,
                        timestamp_type=ts_type,
                        source_field=src_field,
                        source_identifier=source_id,
                        event_description=desc,
                        parsed=parsed,
                        extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                        confidence_score=0.90 if parsed.timestamp_utc else 0.70,
                    )
                )
                rec_idx += 1

    elif ext == ".txt":
        txt_doc, _ = extract_txt_document(file_path)
        text_content = txt_doc.get("text_content", "")

    # Extract strictly contextualized inline timestamps from text body (bounded heuristic)
    if text_content:
        seen_inline = set()
        for line in text_content.splitlines():
            line_clean = line.strip()
            if not line_clean:
                continue
            matches: List[str] = [m.group(1) for m in CONTEXTUAL_TEXT_TS_RE.finditer(line_clean)]
            if not matches:
                matches = [m.group(1) for m in EXPLICIT_TZ_ISO_RE.finditer(line_clean)]

            for raw_ts in matches:
                if raw_ts in seen_inline:
                    continue
                seen_inline.add(raw_ts)
                parsed = parse_and_normalize_timestamp(raw_ts)
                candidates.append(
                    _build_observation_payload(
                        evidence=evidence,
                        record_index=rec_idx,
                        timestamp_raw=raw_ts,
                        timestamp_type="document_inline_time",
                        source_field="DOCUMENT:inline_context",
                        source_identifier=source_id,
                        event_description=line_clean[:240],
                        parsed=parsed,
                        extraction_method="inferred_bounded",
                        confidence_score=0.65,
                    )
                )
                rec_idx += 1

    return candidates


def _extract_log_candidates(evidence: Evidence, file_path: Path) -> List[Dict[str, Any]]:
    """Extract temporal observations from structured (JSON/CSV) and line logs (ISO/Syslog/Apache/Unix)."""
    candidates: List[Dict[str, Any]] = []
    ext = file_path.suffix.lower()
    default_source = evidence.source_device or evidence.original_filename

    try:
        raw_content = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return candidates

    if ext == ".json":
        data = None
        try:
            data = json.loads(raw_content)
        except Exception:
            lines = [ln.strip() for ln in raw_content.splitlines() if ln.strip()]
            nd_items = []
            for ln in lines:
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        nd_items.append(obj)
                except Exception:
                    pass
            data = nd_items if nd_items else None

        records = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        for idx, item in enumerate(records):
            if not isinstance(item, dict):
                continue
            keys = list(item.keys())
            ts_key = _find_matching_key(keys, TIMESTAMP_KEYS)
            ev_key = _find_matching_key(keys, EVENT_KEYS)
            src_key = _find_matching_key(keys, SOURCE_KEYS)
            raw_ts = item.get(ts_key) if ts_key else None
            if raw_ts is None:
                continue
            raw_str = str(raw_ts).strip()
            src_id = str(item.get(src_key)).strip() if (src_key and item.get(src_key)) else default_source
            ev_desc = str(item.get(ev_key)).strip() if (ev_key and item.get(ev_key)) else json.dumps(item)[:240]
            parsed = parse_and_normalize_timestamp(raw_str)
            candidates.append(
                _build_observation_payload(
                    evidence=evidence,
                    record_index=idx,
                    timestamp_raw=raw_str,
                    timestamp_type="event_time",
                    source_field=f"LOG:json.{ts_key}",
                    source_identifier=src_id,
                    event_description=ev_desc[:240],
                    parsed=parsed,
                    extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                    confidence_score=0.95 if parsed.timestamp_utc else 0.70,
                )
            )
        return candidates

    if ext == ".csv":
        lines = [ln for ln in raw_content.splitlines() if ln.strip()]
        if not lines:
            return candidates
        delim = ","
        try:
            delim = csv.Sniffer().sniff("\n".join(lines[:10])).delimiter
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
        if not ts_col:
            return candidates
        for idx, row in enumerate(reader):
            raw_ts = row.get(ts_col)
            if not raw_ts or not str(raw_ts).strip():
                continue
            raw_str = str(raw_ts).strip()
            src_id = str(row.get(src_col)).strip() if (src_col and row.get(src_col)) else default_source
            ev_desc = str(row.get(ev_col)).strip() if (ev_col and row.get(ev_col)) else str(row)[:240]
            parsed = parse_and_normalize_timestamp(raw_str)
            candidates.append(
                _build_observation_payload(
                    evidence=evidence,
                    record_index=idx,
                    timestamp_raw=raw_str,
                    timestamp_type="event_time",
                    source_field=f"LOG:csv.{ts_col}",
                    source_identifier=src_id,
                    event_description=ev_desc[:240],
                    parsed=parsed,
                    extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                    confidence_score=0.95 if parsed.timestamp_utc else 0.70,
                )
            )
        return candidates

    # Plaintext .log / .syslog / access logs
    lines = [ln.rstrip("\r\n") for ln in raw_content.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        raw_ts = None
        src_field = "LOG:plaintext"
        event_text = line

        m_apache = APACHE_TIMESTAMP_RE.search(line)
        m_iso = ISO_TIMESTAMP_RE.search(line)
        m_br = BRACKET_DATE_RE.search(line)
        m_sys = SYSLOG_TIMESTAMP_RE.search(line)
        m_epoch = re.match(r"^(?:\[)?(\d{10}(?:\.\d{1,6})?|\d{13})(?:\])?[\s,:\-]+(.+)$", line)

        if m_apache:
            raw_ts = m_apache.group(1)
            src_field = "LOG:apache_clf"
            event_text = line[m_apache.end():].strip() or line
        elif m_iso and m_iso.start() < 25:
            raw_ts = m_iso.group(1)
            src_field = "LOG:iso8601"
            event_text = line[m_iso.end():].lstrip(" -:[]") or line
        elif m_br and m_br.start() < 15:
            raw_ts = m_br.group(1)
            src_field = "LOG:bracket_datetime"
            event_text = line[m_br.end():].lstrip(" -:[]") or line
        elif m_sys and m_sys.start() == 0:
            raw_ts = m_sys.group(1)
            src_field = "LOG:syslog"
            event_text = line[m_sys.end():].lstrip(" -:[]") or line
        elif m_epoch:
            raw_ts = m_epoch.group(1)
            src_field = "LOG:unix_epoch"
            event_text = m_epoch.group(2).strip()
        else:
            # Check explicit malformed timestamps preceded by clear line header (e.g. '2026-99-99T99:99:99')
            m_bad = re.match(r"^(\d{4}[-/]\d{2}[-/]\d{2}[T ]\d{2}:\d{2}:\d{2}\S*)\s+(.+)$", line)
            if m_bad:
                raw_ts = m_bad.group(1)
                src_field = "LOG:malformed"
                event_text = m_bad.group(2).strip()

        if not raw_ts:
            continue

        m_ip = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line)
        src_id = m_ip.group(0) if m_ip else default_source
        if not m_ip and src_field in ("LOG:syslog", "LOG:iso8601", "LOG:bracket_datetime", "LOG:malformed"):
            m_host = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.\-]{1,63})(?::|\s+)", event_text)
            if m_host:
                tok = m_host.group(1)
                if tok.upper() not in ("INFO", "WARN", "WARNING", "ERROR", "DEBUG", "TRACE", "CRITICAL", "FATAL", "GET", "POST", "PUT", "DELETE"):
                    src_id = tok

        parsed = parse_and_normalize_timestamp(raw_ts)
        candidates.append(
            _build_observation_payload(
                evidence=evidence,
                record_index=idx,
                timestamp_raw=raw_ts,
                timestamp_type="event_time",
                source_field=src_field,
                source_identifier=src_id,
                event_description=event_text[:240],
                parsed=parsed,
                extraction_method="normalized" if parsed.alignment_status == "NORMALIZED" else "extracted",
                confidence_score=0.95 if parsed.timestamp_utc else 0.70,
            )
        )

    return candidates


def extract_evidence_temporal_observations(
    db: Session,
    evidence: Evidence,
) -> Dict[str, Any]:
    """Extract and idempotently persist TemporalObservation rows for a single evidence item."""
    file_path = get_evidence_file_path(evidence)
    if not file_path.exists():
        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="temporal_extraction",
                status="error",
                message=f"Evidence file missing on disk during temporal extraction: {file_path}",
            )
        )
        db.commit()
        return {"evidence_id": evidence.id, "extracted_count": 0, "skipped_existing": 0}

    ftype = (evidence.file_type or "").upper()
    if ftype == "IMAGE":
        candidates = _extract_image_candidates(evidence, file_path)
    elif ftype == "DOCUMENT":
        candidates = _extract_document_candidates(evidence, file_path)
    elif ftype == "LOG":
        candidates = _extract_log_candidates(evidence, file_path)
    else:
        candidates = []

    # Fallback/supplement: preserve ingestion uploaded_at only if no domain timestamps were found?
    # Better: DO NOT pollute forensic artifact timelines with ingestion uploaded_at unless requested,
    # keeping extracted observations strictly reflective of artifact evidence metadata/events.
    created_count = 0
    skipped_count = 0

    try:
        for item in candidates:
            existing = (
                db.query(TemporalObservation)
                .filter(
                    TemporalObservation.evidence_id == item["evidence_id"],
                    TemporalObservation.source_field == item["source_field"],
                    TemporalObservation.record_index == item["record_index"],
                    TemporalObservation.timestamp_raw == item["timestamp_raw"],
                )
                .first()
            )
            if existing:
                skipped_count += 1
                continue

            db.add(TemporalObservation(**item))
            created_count += 1

        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="temporal_extraction",
                status="success",
                message=(
                    f"Temporal extraction completed for {evidence.original_filename}: "
                    f"{created_count} new observation(s), {skipped_count} existing preserved."
                ),
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "evidence_id": evidence.id,
        "extracted_count": created_count,
        "skipped_existing": skipped_count,
    }


def extract_case_temporal_observations(
    db: Session,
    case_id: int,
    evidence_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Extract temporal observations across all (or selected) evidence items in a case."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    query = db.query(Evidence).filter(Evidence.case_id == case_id)
    if evidence_ids is not None:
        if not evidence_ids:
            return {
                "case_id": case_id,
                "processed_evidence_count": 0,
                "newly_extracted_observations": 0,
                "preserved_existing_observations": 0,
            }
        # Enforce case ownership check if specific IDs supplied
        matched = query.filter(Evidence.id.in_(evidence_ids)).all()
        if len(matched) != len(set(evidence_ids)):
            raise LookupError(
                f"One or more requested evidence IDs were not found in Case ID {case_id}."
            )
        evidence_items = matched
    else:
        evidence_items = query.order_by(Evidence.id.asc()).all()

    total_new = 0
    total_preserved = 0
    for ev in evidence_items:
        res = extract_evidence_temporal_observations(db=db, evidence=ev)
        total_new += res["extracted_count"]
        total_preserved += res["skipped_existing"]

    return {
        "case_id": case_id,
        "processed_evidence_count": len(evidence_items),
        "newly_extracted_observations": total_new,
        "preserved_existing_observations": total_preserved,
    }
