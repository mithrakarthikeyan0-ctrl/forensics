"""Comprehensive test suite for Milestone 2D: Temporal Intelligence & Evidence Alignment."""

import io
import json
import struct
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.temporal import (
    align_case_temporal_endpoint,
    extract_case_temporal_endpoint,
    get_case_clock_analysis_endpoint,
    get_case_temporal_timeline_endpoint,
    list_case_temporal_observations_endpoint,
)
from app.core.database import SessionLocal, init_db
from app.models.case import Case
from app.models.processing_log import ProcessingLog
from app.models.temporal import ClockOffsetEstimate, TemporalObservation
from app.schemas.case import CaseCreate
from app.schemas.temporal import (
    AnchorInput,
    DeviceAnchorSpecification,
    TemporalAlignRequest,
    TemporalExtractRequest,
)
from app.services.hasher import calculate_sha256
from app.services.ingestion import get_case_upload_dir, ingest_evidence_file
from app.services.temporal import (
    AnchorPoint,
    as_utc,
    estimate_clock_model,
    parse_and_normalize_timestamp,
)


@pytest.fixture(scope="module")
def db_session():
    """Initialize DB and yield session."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _new_case(db: Session, suffix: str) -> Case:
    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    return create_case(
        case_in=CaseCreate(
            case_name=f"Temporal Case {suffix}",
            case_number=f"CAS-TMP-{suffix}-{ts}",
            description="Milestone 2D temporal alignment testing.",
        ),
        db=db,
    )


def _build_exif_jpeg(
    capture_dt: str,
    offset_orig: str | None = None,
    gps_date: str | None = None,
    gps_hms: tuple[int, int, int] | None = None,
    make: str = "Canon",
    model: str = "EOS-R5",
) -> bytes:
    """Create a synthetic valid JPEG containing EXIF timestamps and optional GPS UTC fix."""
    endian = "<"
    tiff = bytearray(b"II\x2a\x00\x08\x00\x00\x00")
    # Reserve IFD0: 2 + 4*12 + 4 = 54 bytes (offsets 8..61)
    ifd0_count = 4 if (gps_date and gps_hms) else 3
    ifd0_size = 2 + ifd0_count * 12 + 4
    tiff.extend(b"\x00" * ifd0_size)

    def _add_ascii(text: str) -> tuple[int, int]:
        raw = text.encode("ascii") + b"\x00"
        off = len(tiff)
        tiff.extend(raw)
        return off, len(raw)

    off_make, len_make = _add_ascii(make)
    off_model, len_model = _add_ascii(model)
    off_cap, len_cap = _add_ascii(capture_dt)
    off_off = _add_ascii(offset_orig) if offset_orig else (0, 0)

    # SubIFD
    sub_entries = [
        struct.pack(f"{endian}HHI4s", 0x9003, 2, len_cap, struct.pack(f"{endian}I", off_cap)),
    ]
    if offset_orig:
        sub_entries.append(
            struct.pack(f"{endian}HHI4s", 0x9011, 2, off_off[1], struct.pack(f"{endian}I", off_off[0]))
        )
    sub_ifd_off = len(tiff)
    tiff.extend(struct.pack(f"{endian}H", len(sub_entries)) + b"".join(sub_entries) + b"\x00\x00\x00\x00")

    gps_ifd_off = 0
    if gps_date and gps_hms:
        off_gdate, len_gdate = _add_ascii(gps_date)
        off_grational = len(tiff)
        for val in gps_hms:
            tiff.extend(struct.pack(f"{endian}II", val, 1))
        gps_entries = [
            struct.pack(f"{endian}HHI4s", 0x0007, 5, 3, struct.pack(f"{endian}I", off_grational)),
            struct.pack(f"{endian}HHI4s", 0x001D, 2, len_gdate, struct.pack(f"{endian}I", off_gdate)),
        ]
        gps_ifd_off = len(tiff)
        tiff.extend(struct.pack(f"{endian}H", len(gps_entries)) + b"".join(gps_entries) + b"\x00\x00\x00\x00")

    ifd0_entries = [
        struct.pack(f"{endian}HHI4s", 0x010F, 2, len_make, struct.pack(f"{endian}I", off_make)),
        struct.pack(f"{endian}HHI4s", 0x0110, 2, len_model, struct.pack(f"{endian}I", off_model)),
        struct.pack(f"{endian}HHI4s", 0x8769, 4, 1, struct.pack(f"{endian}I", sub_ifd_off)),
    ]
    if gps_ifd_off:
        ifd0_entries.append(
            struct.pack(f"{endian}HHI4s", 0x8825, 4, 1, struct.pack(f"{endian}I", gps_ifd_off))
        )

    ifd0_bytes = struct.pack(f"{endian}H", len(ifd0_entries)) + b"".join(ifd0_entries) + b"\x00\x00\x00\x00"
    tiff[8 : 8 + len(ifd0_bytes)] = ifd0_bytes

    app1_payload = b"Exif\x00\x00" + bytes(tiff)
    app1_seg = b"\xFF\xE1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    sof0 = b"\xFF\xC0\x00\x0B\x08\x00\x10\x00\x10\x01\x01\x11\x00"
    return b"\xFF\xD8" + app1_seg + sof0 + b"\xFF\xD9"


def _build_pdf_with_dates(creation: str, mod: str) -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R >> endobj\n"
        + f"4 0 obj << /Author (Analyst) /CreationDate ({creation}) /ModDate ({mod}) >> endobj\n".encode("latin-1")
        + b"%%EOF\n"
    )


def _build_docx_with_dates(created_iso: str, modified_iso: str, body_text: str) -> bytes:
    buf = io.BytesIO()
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/">'
        f"<dc:creator>ForensicBot</dc:creator>"
        f"<dcterms:created>{created_iso}</dcterms:created>"
        f"<dcterms:modified>{modified_iso}</dcterms:modified>"
        "</cp:coreProperties>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body_text}</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


# =============================================================================
# 1. Timezone Normalization Tests (Phase 3)
# =============================================================================

def test_timezone_normalization_comprehensive():
    """Verify UTC, +/- offsets, DST transitions, unknown TZ, ambiguous/nonexistent DST, and date-only."""
    # UTC
    r_utc = parse_and_normalize_timestamp("2026-06-15T10:30:00Z")
    assert r_utc.timezone_status == "UTC"
    assert r_utc.timestamp_utc == datetime(2026, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
    assert r_utc.timestamp_precision == "SECOND"

    # Positive offset (+05:30 -> 05:00 UTC)
    r_pos = parse_and_normalize_timestamp("2026-06-15T10:30:00+05:30")
    assert r_pos.timezone_status == "KNOWN_OFFSET"
    assert r_pos.timezone_original == "+05:30"
    assert r_pos.timestamp_utc == datetime(2026, 6, 15, 5, 0, 0, tzinfo=timezone.utc)

    # Negative offset (-07:00 Apache CLF)
    r_neg = parse_and_normalize_timestamp("10/Oct/2000:13:55:36 -0700")
    assert r_neg.timezone_status == "KNOWN_OFFSET"
    assert r_neg.timestamp_utc == datetime(2000, 10, 10, 20, 55, 36, tzinfo=timezone.utc)

    # DST winter (-05:00) vs summer (-04:00) in America/New_York
    r_win = parse_and_normalize_timestamp("2026-01-15T12:00:00", timezone_hint="America/New_York")
    r_sum = parse_and_normalize_timestamp("2026-07-15T12:00:00", timezone_hint="America/New_York")
    assert r_win.timestamp_utc == datetime(2026, 1, 15, 17, 0, 0, tzinfo=timezone.utc)
    assert r_sum.timestamp_utc == datetime(2026, 7, 15, 16, 0, 0, tzinfo=timezone.utc)

    # Ambiguous fall-back local time (2026-11-01 01:30:00 occurs twice in America/New_York)
    r_amb = parse_and_normalize_timestamp("2026-11-01T01:30:00", timezone_hint="America/New_York")
    assert r_amb.timezone_status == "AMBIGUOUS_LOCAL"
    assert r_amb.timestamp_utc is None
    assert r_amb.alignment_status == "REVIEW_REQUIRED"
    assert "candidate_utc_fold0" in r_amb.provenance

    # Nonexistent spring-forward local time (2026-03-08 02:30:00 skipped in America/New_York)
    r_non = parse_and_normalize_timestamp("2026-03-08T02:30:00", timezone_hint="America/New_York")
    assert r_non.timezone_status == "NONEXISTENT_LOCAL"
    assert r_non.timestamp_utc is None
    assert r_non.alignment_status == "INVALID_TIMESTAMP"

    # Unknown timezone MUST NOT invent UTC or machine local time
    r_unk = parse_and_normalize_timestamp("2026:10:17 14:30:00")
    assert r_unk.timezone_status == "UNKNOWN"
    assert r_unk.timestamp_utc is None
    assert r_unk.timestamp_raw == "2026:10:17 14:30:00"
    assert r_unk.alignment_status == "TIMEZONE_UNKNOWN"

    # Date-only preserves low precision without inventing 00:00:00 UTC
    r_date = parse_and_normalize_timestamp("2026-03-15")
    assert r_date.timestamp_precision == "DATE_ONLY"
    assert r_date.timestamp_utc is None
    assert r_date.base_uncertainty_seconds == 43200.0

    # Syslog missing year
    r_sys = parse_and_normalize_timestamp("Oct 11 22:14:15")
    assert r_sys.timestamp_precision == "MISSING_YEAR"
    assert r_sys.timezone_status == "UNKNOWN"
    assert r_sys.timestamp_utc is None

    # Malformed timestamp
    r_bad = parse_and_normalize_timestamp("2026-02-30T25:99:00Z")
    assert r_bad.timezone_status == "INVALID"
    assert r_bad.alignment_status == "INVALID_TIMESTAMP"
    assert r_bad.timestamp_utc is None


# =============================================================================
# 2. Clock Offset & Drift Modeling Tests (Phase 4 & 5)
# =============================================================================

def test_clock_offset_positive_negative_and_zero():
    """Verify positive (+480s), negative (-300s), and zero clock offsets + timestamp correction."""
    ref = datetime(2026, 6, 1, 10, 30, 0, tzinfo=timezone.utc)

    # Positive offset (+480s): device reports 10:38:00 when actual UTC is 10:30:00
    m_pos = estimate_clock_model(
        "cam-1",
        "GPS_UTC",
        [AnchorPoint(reference_time_utc=ref, device_time_utc=ref + timedelta(seconds=480))],
        prefer_measured_single=True,
    )
    assert m_pos.model_type == "OFFSET_ONLY"
    assert m_pos.measurement_kind == "OBSERVED_DELTA"
    assert m_pos.drift_rate_sps is None
    assert pytest.approx(m_pos.offset_seconds, abs=1e-4) == 480.0
    corrected, unc, status, _ = m_pos.correct_timestamp(ref + timedelta(seconds=480))
    assert corrected == ref
    assert status == "PARTIALLY_ALIGNED"  # Single-anchor delta is not a multi-anchor calibration
    assert unc > 0

    # Negative offset (-300s)
    m_neg = estimate_clock_model(
        "cam-2",
        "NTP",
        [AnchorPoint(reference_time_utc=ref, device_time_utc=ref - timedelta(seconds=300))],
    )
    assert pytest.approx(m_neg.offset_seconds, abs=1e-4) == -300.0
    corr_neg, _, _, _ = m_neg.correct_timestamp(ref - timedelta(seconds=300))
    assert corr_neg == ref

    # Zero offset
    m_zero = estimate_clock_model(
        "cam-3",
        "NTP",
        [AnchorPoint(reference_time_utc=ref, device_time_utc=ref)],
    )
    assert pytest.approx(m_zero.offset_seconds, abs=1e-4) == 0.0


def test_clock_drift_linear_outliers_inconsistent_and_insufficient():
    """Verify linear drift recovery, MAD outlier rejection, inconsistent rejection, and insufficient anchors."""
    t0 = datetime(2026, 6, 1, 0, 0, 0, tzinfo=timezone.utc)
    true_offset = 120.0
    true_drift = 0.002  # +0.002 s/s (+172.8 s/day)

    # 1. Gradual clock drift across 5 clean anchors over 4 hours
    anchors_drift = []
    for hr in range(5):
        elapsed = hr * 3600.0
        t_ref = t0 + timedelta(seconds=elapsed)
        t_dev = t_ref + timedelta(seconds=true_offset + true_drift * elapsed)
        anchors_drift.append(AnchorPoint(reference_time_utc=t_ref, device_time_utc=t_dev))

    m_drift = estimate_clock_model("host-a", "NTP", anchors_drift)
    assert m_drift.model_type == "OFFSET_AND_DRIFT"
    assert m_drift.anchor_count == 5
    assert m_drift.inlier_count == 5
    assert pytest.approx(m_drift.offset_seconds, abs=1e-3) == true_offset
    assert pytest.approx(m_drift.drift_rate_sps, abs=1e-6) == true_drift
    assert m_drift.residual_error_seconds < 0.01

    # Invert mid-span timestamp at elapsed=5400s
    t_mid_ref = t0 + timedelta(seconds=5400.0)
    t_mid_dev = t_mid_ref + timedelta(seconds=true_offset + true_drift * 5400.0)
    corr_mid, unc_mid, status_mid, _ = m_drift.correct_timestamp(t_mid_dev)
    assert abs((corr_mid - t_mid_ref).total_seconds()) < 1e-2
    assert status_mid == "ALIGNED"
    assert unc_mid > 0

    # 2. Drift with 1 extreme outlier (+5000s spike at hr=2) -> outlier rejected cleanly
    anchors_outlier = list(anchors_drift)
    anchors_outlier[2] = AnchorPoint(
        reference_time_utc=t0 + timedelta(seconds=7200.0),
        device_time_utc=t0 + timedelta(seconds=7200.0 + true_offset + true_drift * 7200.0 + 5000.0),
    )
    m_outlier = estimate_clock_model("host-b", "NTP", anchors_outlier)
    assert m_outlier.model_type == "OFFSET_AND_DRIFT"
    assert m_outlier.inlier_count == 4
    assert sum(1 for a in m_outlier.supporting_anchors if a["is_outlier"]) == 1
    assert pytest.approx(m_outlier.drift_rate_sps, abs=1e-5) == true_drift

    # 3. Inconsistent contradictory anchors (+500, -450, +900, -300 within 10 mins)
    anchors_bad = [
        AnchorPoint(t0, t0 + timedelta(seconds=500)),
        AnchorPoint(t0 + timedelta(seconds=120), t0 + timedelta(seconds=120 - 450)),
        AnchorPoint(t0 + timedelta(seconds=240), t0 + timedelta(seconds=240 + 900)),
        AnchorPoint(t0 + timedelta(seconds=360), t0 + timedelta(seconds=360 - 300)),
    ]
    m_bad = estimate_clock_model("host-bad", "NTP", anchors_bad)
    assert m_bad.model_type == "INCONSISTENT"
    corr_bad, _, status_bad, _ = m_bad.correct_timestamp(t0 + timedelta(seconds=50))
    assert corr_bad is None
    assert status_bad == "REVIEW_REQUIRED"

    # 4. Insufficient anchors (0 anchors)
    m_empty = estimate_clock_model("host-none", "NTP", [])
    assert m_empty.model_type == "INSUFFICIENT"
    corr_none, _, status_none, _ = m_empty.correct_timestamp(t0)
    assert corr_none is None
    assert status_none == "INSUFFICIENT_ANCHORS"


# =============================================================================
# 3. Multimodal Extraction, Idempotency, History, Case Isolation & API Tests
# =============================================================================

def test_multimodal_temporal_extraction_alignment_and_integrity(db_session: Session):
    """End-to-end test across EXIF(+/-TZ & GPS), PDF, DOCX, TXT, JSON/Syslog/Apache logs."""
    case = _new_case(db_session, "M2D")

    # 1. Image with EXIF camera clock fast by +480s vs GPS UTC fix
    img_bytes = _build_exif_jpeg(
        capture_dt="2026:06:15 10:38:00",
        offset_orig="+00:00",
        gps_date="2026:06:15",
        gps_hms=(10, 30, 0),
        make="Canon",
        model="R5-Fast",
    )
    ev_img_tz = ingest_evidence_file(
        case_id=case.id,
        upload_file=UploadFile(file=io.BytesIO(img_bytes), filename="gps_calibrated.jpg"),
        db=db_session,
    )

    # 2. Image WITHOUT timezone offset tag
    img_notz_bytes = _build_exif_jpeg(capture_dt="2026:06:15 09:00:00", offset_orig=None, make="Sony", model="A7")
    ev_img_notz = ingest_evidence_file(
        case_id=case.id,
        upload_file=UploadFile(file=io.BytesIO(img_notz_bytes), filename="no_tz_photo.jpg"),
        db=db_session,
    )

    # 3. PDF with CreationDate (+05:30) and partial ModDate (date-only)
    pdf_bytes = _build_pdf_with_dates("D:20260615153000+05'30'", "D:20260616")
    ev_pdf = ingest_evidence_file(
        case_id=case.id,
        upload_file=UploadFile(file=io.BytesIO(pdf_bytes), filename="report.pdf"),
        db=db_session,
    )

    # 4. DOCX with core.created, core.modified, plus body containing bare prose year vs labeled timestamp
    docx_bytes = _build_docx_with_dates(
        "2026-06-15T10:15:00Z",
        "2026-06-15T10:45:00Z",
        "Background from 1998 archive. Incident Time: 2026-06-15T10:25:00Z",
    )
    ev_docx = ingest_evidence_file(
        case_id=case.id,
        upload_file=UploadFile(file=io.BytesIO(docx_bytes), filename="statement.docx"),
        db=db_session,
    )

    # 5. Mixed plain log with ISO8601, Apache CLF, Syslog (missing year), and malformed line
    log_text = (
        "2026-06-15T10:20:00Z auth-srv Login succeeded for analyst\n"
        '192.168.1.50 - - [15/Jun/2026:10:22:00 +0000] "GET /vault HTTP/1.1" 200 512\n'
        "Jun 15 10:25:00 firewall-1 Accepted connection from 10.0.0.5\n"
        "2026-99-99T99:99:99Z broken-srv Corrupted clock string\n"
    ).encode("utf-8")
    ev_log = ingest_evidence_file(
        case_id=case.id,
        upload_file=UploadFile(file=io.BytesIO(log_text), filename="mixed_events.log"),
        db=db_session,
    )

    # Record SHA-256 hashes before temporal processing
    hashes_before = {
        ev.id: calculate_sha256(get_case_upload_dir(case.id) / ev.stored_filename)
        for ev in (ev_img_tz, ev_img_notz, ev_pdf, ev_docx, ev_log)
    }

    # Extract timestamps (twice to verify idempotency)
    ext_1 = extract_case_temporal_endpoint(case_id=case.id, db=db_session)
    assert ext_1.processed_evidence_count == 5
    assert ext_1.newly_extracted_observations >= 10

    ext_2 = extract_case_temporal_endpoint(case_id=case.id, db=db_session)
    assert ext_2.newly_extracted_observations == 0
    assert ext_2.preserved_existing_observations == ext_1.newly_extracted_observations

    # Verify prose "1998" in DOCX was NOT falsely extracted as an event
    obs_docx = list_case_temporal_observations_endpoint(case_id=case.id, evidence_id=ev_docx.id, db=db_session)
    raws_docx = {o.timestamp_raw for o in obs_docx}
    assert "2026-06-15T10:15:00Z" in raws_docx
    assert "2026-06-15T10:45:00Z" in raws_docx
    assert "2026-06-15T10:25:00Z" in raws_docx
    assert "1998" not in raws_docx

    # Align case observations (auto-detects GPS vs Canon R5-Fast +480s offset!)
    align_res = align_case_temporal_endpoint(
        case_id=case.id,
        payload=TemporalAlignRequest(auto_detect_gps_anchors=True),
        db=db_session,
    )
    assert align_res.active_clock_models == 1
    assert align_res.status_breakdown.get("PARTIALLY_ALIGNED", 0) >= 1
    assert align_res.status_breakdown.get("NORMALIZED", 0) >= 5
    assert align_res.status_breakdown.get("TIMEZONE_UNKNOWN", 0) >= 2  # no-tz image + syslog
    assert align_res.status_breakdown.get("REVIEW_REQUIRED", 0) >= 1  # date-only PDF
    assert align_res.status_breakdown.get("INVALID_TIMESTAMP", 0) >= 1  # corrupted log line

    # Check Canon R5-Fast capture time aligned back from 10:38:00 -> 10:30:00 UTC while raw stays preserved
    obs_img = list_case_temporal_observations_endpoint(case_id=case.id, evidence_id=ev_img_tz.id, db=db_session)
    cap_obs = next(o for o in obs_img if o.source_field == "EXIF:DateTimeOriginal")
    assert cap_obs.timestamp_raw == "2026:06:15 10:38:00"  # Original NEVER mutated!
    assert cap_obs.alignment_status == "PARTIALLY_ALIGNED"  # Uncorroborated single GPS frame
    assert cap_obs.reliability_metadata["clock_measurement_kind"] == "OBSERVED_DELTA"
    assert pytest.approx(cap_obs.clock_offset_seconds, abs=1e-4) == 480.0
    assert cap_obs.aligned_timestamp_utc == datetime(2026, 6, 15, 10, 30, 0, tzinfo=timezone.utc)

    # Re-align with a custom offset (+600s) and verify historical alignment snapshot & estimate are preserved!
    align_res_2 = align_case_temporal_endpoint(
        case_id=case.id,
        payload=TemporalAlignRequest(
            auto_detect_gps_anchors=False,
            anchor_specifications=[
                DeviceAnchorSpecification(
                    device_identifier="Canon R5-Fast",
                    reference_source="MANUAL_NTP_OVERRIDE",
                    anchors=[
                        AnchorInput(
                            observation_id=cap_obs.id,
                            reference_time_raw="2026-06-15T10:28:00Z",
                            label="Manual calibration override",
                        )
                    ],
                )
            ],
        ),
        db=db_session,
    )
    assert align_res_2.active_clock_models == 1

    clock_history = get_case_clock_analysis_endpoint(case_id=case.id, active_only=False, db=db_session)
    canon_models = [c for c in clock_history if c.device_identifier == "Canon R5-Fast"]
    assert len(canon_models) == 2
    assert sum(1 for c in canon_models if c.is_active) == 1
    assert sum(1 for c in canon_models if not c.is_active) == 1  # Prior GPS estimate preserved!

    obs_img_after = list_case_temporal_observations_endpoint(case_id=case.id, evidence_id=ev_img_tz.id, db=db_session)
    cap_after = next(o for o in obs_img_after if o.source_field == "EXIF:DateTimeOriginal")
    assert len(cap_after.alignment_history) >= 1
    assert cap_after.alignment_history[-1]["clock_offset_seconds"] == 480.0
    assert cap_after.clock_offset_seconds == 600.0

    # Check unified chronological timeline + filtering
    tl_all = get_case_temporal_timeline_endpoint(case_id=case.id, db=db_session)
    assert tl_all.total_observations == ext_1.newly_extracted_observations
    resolved_dts = [
        o.aligned_timestamp_utc or o.timestamp_utc
        for o in tl_all.timeline
        if (o.aligned_timestamp_utc or o.timestamp_utc) is not None
    ]
    assert resolved_dts == sorted(resolved_dts)

    tl_logs_only = get_case_temporal_timeline_endpoint(case_id=case.id, file_type="LOG", db=db_session)
    assert all(o.file_type == "LOG" for o in tl_logs_only.timeline)

    # Check SHA-256 unchanged and ProcessingLog records created
    for ev in (ev_img_tz, ev_img_notz, ev_pdf, ev_docx, ev_log):
        assert calculate_sha256(get_case_upload_dir(case.id) / ev.stored_filename) == hashes_before[ev.id]
        stages = {
            log.processing_stage
            for log in db_session.query(ProcessingLog).filter(ProcessingLog.evidence_id == ev.id).all()
        }
        assert "temporal_extraction" in stages
        assert "temporal_alignment" in stages


def test_temporal_api_case_isolation_and_error_cases(db_session: Session):
    """Verify 404 for missing case, empty case observations, cross-case rejection, and invalid anchor inputs."""
    # 1. Invalid case_id -> 404 across endpoints
    for fn in (
        lambda: extract_case_temporal_endpoint(case_id=99999988, db=db_session),
        lambda: list_case_temporal_observations_endpoint(case_id=99999988, db=db_session),
        lambda: align_case_temporal_endpoint(case_id=99999988, db=db_session),
        lambda: get_case_temporal_timeline_endpoint(case_id=99999988, db=db_session),
        lambda: get_case_clock_analysis_endpoint(case_id=99999988, db=db_session),
    ):
        with pytest.raises(HTTPException) as exc:
            fn()
        assert exc.value.status_code == 404

    # 2. Empty case -> empty observation list & timeline cleanly
    case_empty = _new_case(db_session, "EMPTY")
    obs_empty = list_case_temporal_observations_endpoint(case_id=case_empty.id, db=db_session)
    assert obs_empty == []
    tl_empty = get_case_temporal_timeline_endpoint(case_id=case_empty.id, db=db_session)
    assert tl_empty.total_observations == 0
    assert tl_empty.timeline == []

    # 3. Cross-case isolation (Case A vs Case B)
    case_a = _new_case(db_session, "ISO-A")
    case_b = _new_case(db_session, "ISO-B")

    ev_a = ingest_evidence_file(
        case_id=case_a.id,
        upload_file=UploadFile(
            file=io.BytesIO(b"2026-07-01T12:00:00Z host-alpha ALPHA-EVENT\n"),
            filename="alpha.log",
        ),
        db=db_session,
    )
    ev_b = ingest_evidence_file(
        case_id=case_b.id,
        upload_file=UploadFile(
            file=io.BytesIO(b"2026-07-01T13:00:00Z host-beta BETA-EVENT\n"),
            filename="beta.log",
        ),
        db=db_session,
    )
    extract_case_temporal_endpoint(case_id=case_a.id, db=db_session)
    extract_case_temporal_endpoint(case_id=case_b.id, db=db_session)

    obs_a = list_case_temporal_observations_endpoint(case_id=case_a.id, db=db_session)
    obs_b = list_case_temporal_observations_endpoint(case_id=case_b.id, db=db_session)
    assert all(o.case_id == case_a.id and o.evidence_id == ev_a.id for o in obs_a)
    assert all(o.case_id == case_b.id and o.evidence_id == ev_b.id for o in obs_b)

    # Cross-case evidence_id filter rejected with 404
    with pytest.raises(HTTPException) as exc_cross_obs:
        list_case_temporal_observations_endpoint(case_id=case_a.id, evidence_id=ev_b.id, db=db_session)
    assert exc_cross_obs.value.status_code == 404

    # Cross-case extract target rejected with 404
    with pytest.raises(HTTPException) as exc_cross_ext:
        extract_case_temporal_endpoint(
            case_id=case_a.id,
            payload=TemporalExtractRequest(evidence_ids=[ev_b.id]),
            db=db_session,
        )
    assert exc_cross_ext.value.status_code == 404

    # Cross-case anchor observation reference rejected with 404
    with pytest.raises(HTTPException) as exc_cross_anchor:
        align_case_temporal_endpoint(
            case_id=case_a.id,
            payload=TemporalAlignRequest(
                anchor_specifications=[
                    DeviceAnchorSpecification(
                        device_identifier="host-alpha",
                        anchors=[
                            AnchorInput(
                                observation_id=obs_b[0].id,
                                reference_time_raw="2026-07-01T13:00:00Z",
                            )
                        ],
                    )
                ]
            ),
            db=db_session,
        )
    assert exc_cross_anchor.value.status_code == 404

    # Invalid anchor timestamp string rejected with 400
    with pytest.raises(HTTPException) as exc_bad_ts:
        align_case_temporal_endpoint(
            case_id=case_a.id,
            payload=TemporalAlignRequest(
                anchor_specifications=[
                    DeviceAnchorSpecification(
                        device_identifier="host-alpha",
                        anchors=[
                            AnchorInput(
                                device_time_raw="not-a-timestamp",
                                reference_time_raw="2026-07-01T12:00:00Z",
                            )
                        ],
                    )
                ]
            ),
            db=db_session,
        )
    assert exc_bad_ts.value.status_code == 400


# =============================================================================
# 4. Forensic Audit Regression Tests (Uncertainty, Semantics, GPS, Scoping)
# =============================================================================

def test_uncertainty_propagation_and_precision_bounds():
    """Verify GUM uniform quantization-to-1sigma conversion, quadrature math, and >24h offset bounds."""
    import math
    from app.services.temporal.timezone_normalizer import (
        PRECISION_UNCERTAINTY_SECONDS,
        quantization_half_width_to_sigma,
    )

    assert PRECISION_UNCERTAINTY_SECONDS["MICROSECOND"] == 0.0000005
    assert PRECISION_UNCERTAINTY_SECONDS["MILLISECOND"] == 0.0005
    assert PRECISION_UNCERTAINTY_SECONDS["SECOND"] == 0.5
    assert PRECISION_UNCERTAINTY_SECONDS["MINUTE"] == 30.0
    assert PRECISION_UNCERTAINTY_SECONDS["HOUR"] == 1800.0
    assert PRECISION_UNCERTAINTY_SECONDS["DATE_ONLY"] == 43200.0
    assert pytest.approx(quantization_half_width_to_sigma(0.5), abs=1e-6) == 0.5 / math.sqrt(3.0)

    # Offset-only uncertainty propagation and 24h applicability window
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    m_off = estimate_clock_model(
        "dev-u",
        "NTP",
        [
            AnchorPoint(t0, t0 + timedelta(seconds=100), base_uncertainty_seconds=0.5),
            AnchorPoint(t0 + timedelta(seconds=600), t0 + timedelta(seconds=702), base_uncertainty_seconds=0.5),
        ],
    )
    assert m_off.model_type == "OFFSET_ONLY"
    # Within 24h -> ALIGNED, budget strictly uses 1-sigma quadrature
    corr_in, unc_in, st_in, _ = m_off.correct_timestamp(t0 + timedelta(seconds=300), obs_base_uncertainty=0.5)
    budget = m_off.compute_uncertainty_budget(t0 + timedelta(seconds=300), obs_quant_half_width=0.5)
    assert st_in == "ALIGNED"
    expected_u_c = math.sqrt((0.5 / math.sqrt(3.0)) ** 2 + m_off.uncertainty_seconds ** 2)
    assert pytest.approx(unc_in, abs=1e-5) == expected_u_c
    assert pytest.approx(budget["expanded_uncertainty_95_s"], abs=1e-5) == 2.0 * expected_u_c

    # Applied 72h after anchor epoch -> downgraded to PARTIALLY_ALIGNED
    _, _, st_far, expl_far = m_off.correct_timestamp(t0 + timedelta(hours=72), obs_base_uncertainty=0.5)
    assert st_far == "PARTIALLY_ALIGNED"
    assert ">24h window" in expl_far


def test_status_semantics_precision_vs_timezone():
    """Verify DATE_ONLY/MONTH_ONLY/YEAR_ONLY remain REVIEW_REQUIRED independently of timezone_status."""
    # Date-only without TZ -> timezone_status=UNKNOWN, precision=DATE_ONLY, alignment=REVIEW_REQUIRED
    d1 = parse_and_normalize_timestamp("2026-03-15")
    assert d1.timestamp_precision == "DATE_ONLY"
    assert d1.timezone_status == "UNKNOWN"
    assert d1.alignment_status == "REVIEW_REQUIRED"
    assert d1.timestamp_utc is None

    # Date-only WITH TZ -> timezone_status=KNOWN_OFFSET, precision=DATE_ONLY, alignment=REVIEW_REQUIRED
    d2 = parse_and_normalize_timestamp("2026-03-15", timezone_hint="+05:30")
    assert d2.timestamp_precision == "DATE_ONLY"
    assert d2.timezone_status == "KNOWN_OFFSET"
    assert d2.alignment_status == "REVIEW_REQUIRED"

    # Month-only with UTC -> timezone_status=UTC, precision=MONTH_ONLY, alignment=REVIEW_REQUIRED
    m1 = parse_and_normalize_timestamp("2026-03", timezone_hint="Z")
    assert m1.timestamp_precision == "MONTH_ONLY"
    assert m1.timezone_status == "UTC"
    assert m1.alignment_status == "REVIEW_REQUIRED"

    # Year-only -> precision=YEAR_ONLY, alignment=REVIEW_REQUIRED
    y1 = parse_and_normalize_timestamp("2026")
    assert y1.timestamp_precision == "YEAR_ONLY"
    assert y1.timezone_status == "UNKNOWN"
    assert y1.alignment_status == "REVIEW_REQUIRED"


def test_gps_incomplete_fractional_and_corrupted_handling(tmp_path: Path):
    """Verify EXIF GPSTimeStamp fractional seconds (1e-5), out-of-range rationals, and missing GPSDateStamp."""
    from app.services.extractors.image_extractor import extract_image_features

    # Build EXIF with fractional GPS seconds (10:30:05.000010 -> 1e-5) and missing GPSDateStamp
    endian = "<"
    tiff = bytearray(b"II\x2a\x00\x08\x00\x00\x00")
    tiff.extend(b"\x00" * (2 + 12 + 4))  # 1 IFD0 entry (GPS IFD pointer)

    off_grational = len(tiff)
    # hh=10/1, mm=30/1, ss=500001/100000 => 5.00001s (previously broke split('.') on '1e-05'!)
    for num, den in ((10, 1), (30, 1), (500001, 100000)):
        tiff.extend(struct.pack(f"{endian}II", num, den))

    gps_entries = [struct.pack(f"{endian}HHI4s", 0x0007, 5, 3, struct.pack(f"{endian}I", off_grational))]
    gps_off = len(tiff)
    tiff.extend(struct.pack(f"{endian}H", len(gps_entries)) + b"".join(gps_entries) + b"\x00\x00\x00\x00")
    tiff[8 : 8 + 18] = struct.pack(f"{endian}H", 1) + struct.pack(f"{endian}HHI4s", 0x8825, 4, 1, struct.pack(f"{endian}I", gps_off)) + b"\x00\x00\x00\x00"

    app1 = b"Exif\x00\x00" + bytes(tiff)
    jpeg = b"\xFF\xD8\xFF\xE1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xFF\xC0\x00\x0B\x08\x00\x10\x00\x10\x01\x01\x11\x00\xFF\xD9"
    p = tmp_path / "gps_frac_nodate.jpg"
    p.write_bytes(jpeg)

    feats, _ = extract_image_features(p)
    assert feats["gps"] is not None
    assert feats["gps"]["gps_timestamp"] == "10:30:05.00001"
    assert "gps_datetime_utc" not in feats["gps"]  # No date invented when GPSDateStamp absent!

    # Test time-only normalization does not fabricate a calendar date
    p_t = parse_and_normalize_timestamp(f"{feats['gps']['gps_timestamp']}Z")
    assert p_t.timestamp_precision == "TIME_ONLY"
    assert p_t.timestamp_utc is None
    assert p_t.alignment_status == "REVIEW_REQUIRED"


def test_clock_scoping_inactive_and_api_mounts(db_session: Session):
    """Verify calibration scoping across devices/cases, inactive model exclusion, and /api vs /api/v1 parity."""
    from app.main import app

    case1 = _new_case(db_session, "SCOPE-1")
    case2 = _new_case(db_session, "SCOPE-2")

    # Same camera make/model in Case 1 across TWO distinct source_device labels
    img1 = _build_exif_jpeg("2026:08:10 12:10:00", "+00:00", "2026:08:10", (12, 0, 0), make="Nikon", model="Z8")
    img2 = _build_exif_jpeg("2026:08:10 14:00:00", "+00:00", None, None, make="Nikon", model="Z8")

    ev1 = ingest_evidence_file(
        case_id=case1.id,
        upload_file=UploadFile(file=io.BytesIO(img1), filename="unitA.jpg"),
        source_device="unit-A",
        db=db_session,
    )
    ev2 = ingest_evidence_file(
        case_id=case1.id,
        upload_file=UploadFile(file=io.BytesIO(img2), filename="unitB.jpg"),
        source_device="unit-B",
        db=db_session,
    )
    # Case 2 has its own unit-A -> Case 1 calibration MUST NOT leak to Case 2!
    ev_c2 = ingest_evidence_file(
        case_id=case2.id,
        upload_file=UploadFile(file=io.BytesIO(img2), filename="case2_unitA.jpg"),
        source_device="unit-A",
        db=db_session,
    )

    extract_case_temporal_endpoint(case_id=case1.id, db=db_session)
    extract_case_temporal_endpoint(case_id=case2.id, db=db_session)

    # Insert an explicit INACTIVE calibration for unit-B and verify it is ignored
    db_session.add(
        ClockOffsetEstimate(
            case_id=case1.id,
            device_identifier="Nikon Z8 [unit-B]",
            reference_source="INACTIVE_OLD",
            model_type="OFFSET_ONLY",
            measurement_kind="ESTIMATED",
            estimation_method="direct_reference_delta",
            offset_seconds=999.0,
            is_active=False,
        )
    )
    db_session.commit()

    align_case_temporal_endpoint(case_id=case1.id, payload=TemporalAlignRequest(auto_detect_gps_anchors=True), db=db_session)
    align_case_temporal_endpoint(case_id=case2.id, payload=TemporalAlignRequest(auto_detect_gps_anchors=True), db=db_session)

    obs_unit_a = list_case_temporal_observations_endpoint(case_id=case1.id, evidence_id=ev1.id, db=db_session)
    obs_unit_b = list_case_temporal_observations_endpoint(case_id=case1.id, evidence_id=ev2.id, db=db_session)
    obs_case2 = list_case_temporal_observations_endpoint(case_id=case2.id, evidence_id=ev_c2.id, db=db_session)

    # unit-A aligned by GPS (+600s); unit-B unaffected by unit-A or inactive model; Case 2 unaffected by Case 1
    cap_a = next(o for o in obs_unit_a if o.source_field == "EXIF:DateTimeOriginal")
    cap_b = next(o for o in obs_unit_b if o.source_field == "EXIF:DateTimeOriginal")
    cap_c2 = next(o for o in obs_case2 if o.source_field == "EXIF:DateTimeOriginal")

    assert pytest.approx(cap_a.clock_offset_seconds, abs=1e-4) == 600.0
    assert cap_b.clock_offset_seconds is None
    assert cap_b.alignment_status == "NORMALIZED"
    assert cap_c2.clock_offset_seconds is None
    assert cap_c2.alignment_status == "NORMALIZED"

    # Verify both /api and /api/v1 mount all 5 temporal routes in OpenAPI
    openapi = app.openapi()
    for prefix in ("/api", "/api/v1"):
        for suffix in (
            "/cases/{case_id}/temporal/extract",
            "/cases/{case_id}/temporal/observations",
            "/cases/{case_id}/temporal/align",
            "/cases/{case_id}/temporal/timeline",
            "/cases/{case_id}/temporal/clock-analysis",
        ):
            assert f"{prefix}{suffix}" in openapi["paths"]
