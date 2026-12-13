"""Comprehensive test suite for Milestone 2E.1: Core Models, Schemas & Deterministic Claim Extraction."""

import io
import json
import struct
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.claims import (
    create_manual_claim_endpoint,
    extract_case_claims_endpoint,
    get_case_claim_endpoint,
    list_case_claims_endpoint,
)
from app.api.v1.endpoints.temporal import extract_case_temporal_endpoint
from app.core.database import SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.conflict import (
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
)
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.schemas.case import CaseCreate
from app.schemas.conflict import (
    ClaimExtractRequest,
    ConflictAssessmentResponse,
    ManualClaimCreate,
)
from app.services.claim_extractor import (
    CLAIM_EXTRACTOR_VERSION,
    RULE_DOCUMENT_METADATA,
    RULE_IMAGE_METADATA,
    RULE_PROVENANCE,
    RULE_STRUCTURED_LOG,
    RULE_TEMPORAL_OBSERVATION,
    create_manual_claim,
    extract_evidence_claims,
)
from app.services.feature_extraction import get_evidence_file_path, run_feature_extraction
from app.services.hasher import calculate_sha256
from app.services.ingestion import ingest_evidence_file


@pytest.fixture(scope="module")
def db_session():
    """Initialize database schema (preserving existing data) and yield session."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _new_case(db: Session, suffix: str) -> Case:
    ts = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
    return create_case(
        case_in=CaseCreate(
            case_name=f"Claims Case {suffix}",
            case_number=f"CAS-CLM-{suffix}-{ts}",
            description="Milestone 2E.1 claim extraction testing.",
        ),
        db=db,
    )


def _upload(filename: str, content: bytes, content_type: str = "application/octet-stream") -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(content), headers={"content-type": content_type})


def _ingest(
    db: Session,
    case_id: int,
    filename: str,
    content: bytes,
    content_type: str = "text/plain",
    acquisition_method: str = "unit_test",
    source_device: str | None = None,
) -> Evidence:
    return ingest_evidence_file(
        db=db,
        case_id=case_id,
        upload_file=_upload(filename, content, content_type),
        acquisition_method=acquisition_method,
        source_device=source_device,
    )


def _build_exif_jpeg(
    capture_dt: str = "2025:06:15 14:22:10",
    digitized_dt: str = "2025:06:15 14:22:11",
    make: str = "Canon",
    model: str = "EOS-R5",
) -> bytes:
    """Build a minimal valid JPEG with EXIF Make, Model, DateTimeOriginal, and DateTimeDigitized."""
    tiff = bytearray(b"II\x2a\x00\x08\x00\x00\x00")
    # 3 entries in IFD0: Make (0x010F), Model (0x0110), ExifIFDPointer (0x8769)
    ifd0_size = 2 + 3 * 12 + 4
    tiff.extend(b"\x00" * ifd0_size)

    def add_ascii(text: str) -> int:
        off = len(tiff)
        tiff.extend(text.encode("ascii") + b"\x00")
        return off

    make_off = add_ascii(make)
    model_off = add_ascii(model)
    cap_off = add_ascii(capture_dt)
    dig_off = add_ascii(digitized_dt)

    exif_ifd_off = len(tiff)
    exif_entries = bytearray(struct.pack("<H", 2))
    exif_entries.extend(struct.pack("<HHII", 0x9003, 2, len(capture_dt) + 1, cap_off))
    exif_entries.extend(struct.pack("<HHII", 0x9004, 2, len(digitized_dt) + 1, dig_off))
    exif_entries.extend(struct.pack("<I", 0))
    tiff.extend(exif_entries)

    ifd0 = bytearray(struct.pack("<H", 3))
    ifd0.extend(struct.pack("<HHII", 0x010F, 2, len(make) + 1, make_off))
    ifd0.extend(struct.pack("<HHII", 0x0110, 2, len(model) + 1, model_off))
    ifd0.extend(struct.pack("<HHII", 0x8769, 4, 1, exif_ifd_off))
    ifd0.extend(struct.pack("<I", 0))
    tiff[8 : 8 + len(ifd0)] = ifd0

    exif_payload = b"Exif\x00\x00" + bytes(tiff)
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    sof0 = b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x01\x01\x11\x00"
    return b"\xff\xd8" + app1 + sof0 + b"\xff\xd9"


def _build_docx_bytes(author: str, title: str, created_iso: str, modified_iso: str, body_prose: str) -> bytes:
    """Create a valid minimal DOCX zip archive with core.xml metadata and distinct body prose."""
    buf = io.BytesIO()
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        "</Relationships>"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{author}</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{created_iso}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{modified_iso}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body_prose}</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def _build_pdf_bytes(author: str, title: str, creation_pdf_dt: str, body_text: str) -> bytes:
    """Create a minimal readable PDF with Info dictionary metadata."""
    # Simple single-page PDF with Info object
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >>\nendobj\n",
        (
            f"4 0 obj\n<< /Length {len(body_text) + 28} >>\nstream\nBT /F1 12 Tf 10 100 Td ({body_text}) Tj ET\nendstream\nendobj\n".encode(
                "latin-1"
            )
        ),
        (
            f"5 0 obj\n<< /Author ({author}) /Title ({title}) /CreationDate ({creation_pdf_dt}) >>\nendobj\n".encode(
                "latin-1"
            )
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


# =============================================================================
# 1. DATABASE MODELS, CASE CONSISTENCY & CONSTRAINTS
# =============================================================================


def test_db_model_creation_cross_case_and_duplicates(db_session: Session):
    case_a = _new_case(db_session, "DB-A")
    case_b = _new_case(db_session, "DB-B")

    ev_a = _ingest(
        db=db_session,
        case_id=case_a.id,
        filename="a.log",
        content=b'{"timestamp": "2025-07-01T10:00:00Z", "event": "login"}',
        content_type="text/plain",
        acquisition_method="unit_test",
        source_device="host-a",
    )
    ev_b = _ingest(
        db=db_session,
        case_id=case_b.id,
        filename="b.log",
        content=b'{"timestamp": "2025-07-01T10:05:00Z", "event": "logout"}',
        content_type="text/plain",
        acquisition_method="unit_test",
        source_device="host-b",
    )
    obs_b = TemporalObservation(
        case_id=case_b.id,
        evidence_id=ev_b.id,
        timestamp_raw="2025-07-01T10:05:00Z",
        timestamp_type="LOG_ENTRY",
        source_field="LOG:json.timestamp",
        confidence_score=0.9,
    )
    db_session.add(obs_b)
    db_session.commit()
    db_session.refresh(obs_b)

    # Cross-case evidence_id rejected by before_insert listener
    bad_ev_claim = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_b.id,
        claim_origin="machine_extracted",
        modality="log_record",
        claim_type="log_event",
        claim_text="Cross-case test",
        source_field="LOG:json.record",
        extraction_method=RULE_STRUCTURED_LOG,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=0.9,
    )
    db_session.add(bad_ev_claim)
    with pytest.raises(ValueError, match="Case consistency violation"):
        db_session.flush()
    db_session.rollback()

    # Cross-case temporal_observation_id rejected
    bad_to_claim = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a.id,
        temporal_observation_id=obs_b.id,
        claim_origin="machine_extracted",
        modality="temporal_observation",
        claim_type="temporal_assertion",
        claim_text="Cross-case temporal ref",
        source_field="TEMPORAL:LOG:json.timestamp",
        extraction_method=RULE_TEMPORAL_OBSERVATION,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=0.9,
    )
    db_session.add(bad_to_claim)
    with pytest.raises(ValueError, match="does not match"):
        db_session.flush()
    db_session.rollback()

    # Valid claim creation + duplicate machine claim IntegrityError
    c1 = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a.id,
        claim_origin="machine_extracted",
        modality="log_record",
        claim_type="log_event",
        claim_text="Log event login",
        source_field="LOG:json.record",
        source_location_key="0",
        extraction_method=RULE_STRUCTURED_LOG,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=0.95,
    )
    db_session.add(c1)
    db_session.commit()
    db_session.refresh(c1)

    dup = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a.id,
        claim_origin="machine_extracted",
        modality="log_record",
        claim_type="log_event",
        claim_text="Log event login",
        source_field="LOG:json.record",
        source_location_key="0",
        extraction_method=RULE_STRUCTURED_LOG,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=0.95,
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_db_enum_bounds_relationship_and_assessment_constraints(db_session: Session):
    case_a = _new_case(db_session, "ENUM-A")
    case_b = _new_case(db_session, "ENUM-B")

    ev_a1 = _ingest(
        db=db_session,
        case_id=case_a.id,
        filename="c1.txt",
        content=b"item1",
        content_type="text/plain",
        acquisition_method="test",
    )
    ev_a2 = _ingest(
        db=db_session,
        case_id=case_a.id,
        filename="c2.txt",
        content=b"item2",
        content_type="text/plain",
        acquisition_method="test",
    )
    ev_b1 = _ingest(
        db=db_session,
        case_id=case_b.id,
        filename="b1.txt",
        content=b"item3",
        content_type="text/plain",
        acquisition_method="test",
    )

    # Enum & confidence validation
    with pytest.raises(ValueError, match="claim_origin"):
        EvidenceClaim(claim_origin="hallucinated")
    with pytest.raises(ValueError, match="polarity"):
        EvidenceClaim(polarity="maybe")
    with pytest.raises(ValueError, match="confidence_score"):
        EvidenceClaim(confidence_score=1.5)
    with pytest.raises(ValueError, match="confidence_score"):
        EvidenceClaim(confidence_score=-0.1)
    with pytest.raises(ValueError, match="link_status"):
        EvidenceRelationship(link_status="UNKNOWN")
    with pytest.raises(ValueError, match="conflict_category"):
        ConflictAssessment(conflict_category="FAKE_CATEGORY")

    # Create valid claims in case A and case B
    c_a1 = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a1.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="Claim A1",
        source_field="PROVENANCE:acquisition",
        extraction_method=RULE_PROVENANCE,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    c_a2 = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a2.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="Claim A2",
        source_field="PROVENANCE:acquisition",
        extraction_method=RULE_PROVENANCE,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    c_b1 = EvidenceClaim(
        case_id=case_b.id,
        evidence_id=ev_b1.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="Claim B1",
        source_field="PROVENANCE:acquisition",
        extraction_method=RULE_PROVENANCE,
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    db_session.add_all([c_a1, c_a2, c_b1])
    db_session.commit()
    db_session.refresh(c_a1)
    db_session.refresh(c_a2)
    db_session.refresh(c_b1)

    # Self-link rejection
    rel_self = EvidenceRelationship(
        case_id=case_a.id,
        source_claim_id=c_a1.id,
        target_claim_id=c_a1.id,
        relationship_type="SAME_DEVICE",
        link_status="RELATED",
        matching_rationale="Self test",
        relationship_confidence=0.9,
    )
    db_session.add(rel_self)
    with pytest.raises(ValueError, match="Self-relationships"):
        db_session.flush()
    db_session.rollback()

    # Cross-case claim link rejection
    rel_cross = EvidenceRelationship(
        case_id=case_a.id,
        source_claim_id=c_a1.id,
        target_claim_id=c_b1.id,
        relationship_type="SAME_DEVICE",
        link_status="RELATED",
        matching_rationale="Cross case test",
        relationship_confidence=0.9,
    )
    db_session.add(rel_cross)
    with pytest.raises(ValueError, match="Cross-case relationship"):
        db_session.flush()
    db_session.rollback()

    # Valid (A1, A2) followed by reversed duplicate (A2, A1) -> IntegrityError
    rel_ab = EvidenceRelationship(
        case_id=case_a.id,
        source_claim_id=c_a1.id,
        target_claim_id=c_a2.id,
        relationship_type="CROSS_MODAL_REFERENCE",
        link_status="RELATED",
        matching_rationale="Matched on host identifier.",
        relationship_confidence=0.88,
    )
    db_session.add(rel_ab)
    db_session.commit()
    db_session.refresh(rel_ab)
    assert rel_ab.canonical_claim_a_id == min(c_a1.id, c_a2.id)
    assert rel_ab.canonical_claim_b_id == max(c_a1.id, c_a2.id)

    rel_ba_dup = EvidenceRelationship(
        case_id=case_a.id,
        source_claim_id=c_a2.id,
        target_claim_id=c_a1.id,
        relationship_type="CROSS_MODAL_REFERENCE",
        link_status="RELATED",
        matching_rationale="Reversed duplicate.",
        relationship_confidence=0.88,
    )
    db_session.add(rel_ba_dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # ConflictAssessment persistence: INSUFFICIENT_CORROBORATION requires is_conflict=False
    bad_insuff = ConflictAssessment(
        case_id=case_a.id,
        relationship_id=rel_ab.id,
        conflict_category="INSUFFICIENT_CORROBORATION",
        is_conflict=True,
        severity="INFO",
        involved_evidence_ids=[ev_a1.id, ev_a2.id],
        involved_claim_ids=[c_a1.id, c_a2.id],
        detection_method="rule_test",
        model_or_rule_version="v1",
        uncertainty_and_limitations="Missing timezone.",
    )
    db_session.add(bad_insuff)
    with pytest.raises(ValueError, match="is_conflict=False"):
        db_session.flush()
    db_session.rollback()

    good_insuff = ConflictAssessment(
        case_id=case_a.id,
        relationship_id=rel_ab.id,
        conflict_category="INSUFFICIENT_CORROBORATION",
        is_conflict=False,
        severity="INFO",
        involved_evidence_ids=[ev_a1.id, ev_a2.id],
        involved_claim_ids=[c_a1.id, c_a2.id],
        detection_method="rule_test",
        model_or_rule_version="v1",
        uncertainty_and_limitations="Unresolved timezone offset.",
        assessment_status="SUPPRESSED_INSUFFICIENT_CONTEXT",
    )
    db_session.add(good_insuff)
    db_session.commit()
    db_session.refresh(good_insuff)
    assert good_insuff.is_conflict is False

    # Schema consistency check as well
    with pytest.raises(ValidationError):
        ConflictAssessmentResponse(
            id=1,
            case_id=case_a.id,
            relationship_id=rel_ab.id,
            conflict_category="INSUFFICIENT_CORROBORATION",
            is_conflict=True,
            severity="INFO",
            detection_method="rule_test",
            model_or_rule_version="v1",
            uncertainty_and_limitations="Invalid flag test",
            assessment_status="OPEN",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )


# =============================================================================
# 2. DETERMINISTIC CLAIM EXTRACTION TESTS
# =============================================================================


def test_deterministic_extraction_across_modalities_and_idempotency(db_session: Session):
    case = _new_case(db_session, "EXTRACT")

    # 1. Image with EXIF camera + timestamps + injected GPS feature
    img_bytes = _build_exif_jpeg(
        capture_dt="2025:06:15 14:22:10",
        digitized_dt="2025:06:15 14:22:11",
        make="Canon",
        model="EOS-R5",
    )
    ev_img = _ingest(
        db=db_session,
        case_id=case.id,
        filename="photo_exif.jpg",
        content=img_bytes,
        content_type="image/jpeg",
        acquisition_method="camera_sd_dump",
        source_device="Canon_Body_01",
    )
    img_feat = run_feature_extraction(ev_img.id, db_session)
    assert img_feat.extraction_status == "completed"
    # Attach deterministic GPS coordinates into extracted_features (simulating GPS EXIF tag)
    feats_copy = dict(img_feat.extracted_features)
    feats_copy["gps"] = {"latitude": 37.7749, "longitude": -122.4194, "altitude_meters": 15.2}
    img_feat.extracted_features = feats_copy
    db_session.commit()

    # 2. DOCX with metadata AND distinct secret body prose that must NEVER become claims
    docx_secret_prose = "CONFIDENTIAL_PROSE_NEVER_CLAIM suspect walked north at midnight."
    docx_bytes = _build_docx_bytes(
        author="Alice Forensic",
        title="Incident Summary",
        created_iso="2025-06-15T10:00:00Z",
        modified_iso="2025-06-15T11:30:00Z",
        body_prose=docx_secret_prose,
    )
    ev_docx = _ingest(
        db=db_session,
        case_id=case.id,
        filename="report.docx",
        content=docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        acquisition_method="workstation_imaging",
        source_device="Laptop-A",
    )
    run_feature_extraction(ev_docx.id, db_session)

    # 3. PDF with metadata and body text that must NOT be fabricated into claims
    pdf_bytes = _build_pdf_bytes(
        author="Bob Analyst",
        title="Audit Memo",
        creation_pdf_dt="D:20250615090000Z",
        body_text="PDF_PROSE_DO_NOT_EXTRACT arbitrary narrative sentence.",
    )
    ev_pdf = _ingest(
        db=db_session,
        case_id=case.id,
        filename="memo.pdf",
        content=pdf_bytes,
        content_type="application/pdf",
        acquisition_method="email_attachment",
    )
    run_feature_extraction(ev_pdf.id, db_session)

    # 4. Structured logs: JSON + CSV + Apache/Syslog
    json_log = (
        '{"timestamp": "2025-06-15T14:20:00Z", "source": "auth-svc", "event": "user_login_success"}\n'
        '{"timestamp": "2025-06-15T14:25:00Z", "source": "auth-svc", "event": "file_exported"}\n'
    ).encode("utf-8")
    ev_json_log = _ingest(
        db=db_session,
        case_id=case.id,
        filename="auth.log",
        content=json_log,
        content_type="text/plain",
        acquisition_method="siem_export",
        source_device="auth-svc",
    )
    run_feature_extraction(ev_json_log.id, db_session)

    csv_log = (
        "timestamp,source,event\n"
        "2025-06-15T14:21:00Z,firewall-1,allow_tcp_443\n"
        "2025-06-15T14:26:00Z,firewall-1,drop_tcp_22\n"
    ).encode("utf-8")
    ev_csv_log = _ingest(
        db=db_session,
        case_id=case.id,
        filename="fw.csv",
        content=csv_log,
        content_type="text/csv",
        acquisition_method="firewall_export",
    )
    run_feature_extraction(ev_csv_log.id, db_session)

    syslog_lines = (
        '192.168.1.50 - admin [15/Jun/2025:14:22:00 +0000] "GET /export.zip HTTP/1.1" 200 4096\n'
        "Jun 15 14:22:05 db-node sshd[1234]: Accepted publickey for analyst\n"
    ).encode("utf-8")
    ev_sys_log = _ingest(
        db=db_session,
        case_id=case.id,
        filename="mixed.log",
        content=syslog_lines,
        content_type="text/plain",
        acquisition_method="host_log_collection",
    )
    run_feature_extraction(ev_sys_log.id, db_session)

    # Add transformation_history to ev_img provenance to verify provenance history claims
    prov_img = db_session.query(Provenance).filter(Provenance.evidence_id == ev_img.id).first()
    prov_img.source_description = "Extracted from Nikon/Canon CF card slot 1"
    prov_img.transformation_history = [
        {"stage": "ingestion", "action": "sha256_hashed", "timestamp": "2025-06-15T15:00:00Z"},
        {"stage": "feature_extraction", "action": "exif_parsed", "timestamp": "2025-06-15T15:00:02Z"},
    ]
    db_session.commit()

    # Run Milestone 2D temporal extraction so TemporalObservation rows exist
    extract_case_temporal_endpoint(case_id=case.id, payload=None, db=db_session)

    # Record initial file SHA-256 on disk
    disk_sha_before = calculate_sha256(get_evidence_file_path(ev_img))
    assert disk_sha_before == ev_img.sha256_hash

    # Run Claim Extraction via endpoint (First pass)
    res1 = extract_case_claims_endpoint(case_id=case.id, payload=None, db=db_session)
    assert res1.case_id == case.id
    assert res1.processed_evidence_count == 6
    assert res1.newly_extracted_claims > 0
    assert res1.preserved_existing_machine_claims == 0
    assert res1.extractor_version == CLAIM_EXTRACTOR_VERSION

    # Verify Image Claims (camera, gps, EXIF dates, provenance, temporal observations)
    img_claims = db_session.query(EvidenceClaim).filter(EvidenceClaim.evidence_id == ev_img.id).all()
    img_types = {c.claim_type for c in img_claims}
    assert {"device_identity", "location_fix", "temporal_assertion", "provenance_record", "integrity_check"} <= img_types
    cam_claim = next(c for c in img_claims if c.source_field == "EXIF:CameraMakeModel")
    assert cam_claim.object_value == "Canon EOS-R5"
    assert cam_claim.extraction_method == RULE_IMAGE_METADATA
    gps_claim = next(c for c in img_claims if c.source_field == "EXIF:GPSCoordinates")
    assert "37.7749" in gps_claim.claim_text and "-122.4194" in gps_claim.claim_text
    # Neutral provenance integrity wording (must NOT assert file authenticity)
    int_claim = next(c for c in img_claims if c.source_field == "PROVENANCE:integrity_status")
    assert "post-ingestion SHA-256" in int_claim.claim_text
    assert "authentic" not in int_claim.claim_text.lower()
    # Transformation history claims extracted
    custody_claims = [c for c in img_claims if c.source_field == "PROVENANCE:transformation_history"]
    assert len(custody_claims) == 2

    # Verify DOCX & PDF Claims: metadata present, prose NEVER extracted/fabricated
    doc_claims = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id.in_([ev_docx.id, ev_pdf.id]))
        .all()
    )
    assert any(c.source_field == "DOCX:author" and c.object_value == "Alice Forensic" for c in doc_claims)
    assert any(c.source_field == "DOCX:title" and c.object_value == "Incident Summary" for c in doc_claims)
    assert any(c.source_field == "PDF:author" and c.object_value == "Bob Analyst" for c in doc_claims)
    assert any(c.source_field == "PDF:title" and c.object_value == "Audit Memo" for c in doc_claims)
    assert all(RULE_DOCUMENT_METADATA in {c.extraction_method for c in doc_claims if c.modality == "document_metadata"} for _ in [1])
    for c in doc_claims:
        assert "CONFIDENTIAL_PROSE_NEVER_CLAIM" not in c.claim_text
        assert "PDF_PROSE_DO_NOT_EXTRACT" not in c.claim_text

    # Verify Structured Logs Claims (JSON, CSV, Apache/Syslog) + temporal link
    log_claims = (
        db_session.query(EvidenceClaim)
        .filter(
            EvidenceClaim.evidence_id.in_([ev_json_log.id, ev_csv_log.id, ev_sys_log.id]),
            EvidenceClaim.modality == "log_record",
        )
        .all()
    )
    assert len(log_claims) == 6
    assert all(c.extraction_method == RULE_STRUCTURED_LOG for c in log_claims)
    linked_log_claims = [c for c in log_claims if c.temporal_observation_id is not None]
    assert len(linked_log_claims) == 6
    resolved_log_claims = [c for c in linked_log_claims if c.temporal_start_utc is not None]
    unresolved_log_claims = [c for c in linked_log_claims if c.temporal_start_utc is None]
    assert len(resolved_log_claims) == 5
    for lc in resolved_log_claims:
        assert lc.temporal_end_utc is not None
    assert len(unresolved_log_claims) == 1
    assert "sshd" in unresolved_log_claims[0].claim_text

    # Verify TemporalObservation rule claims
    to_claims = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.case_id == case.id, EvidenceClaim.modality == "temporal_observation")
        .all()
    )
    assert len(to_claims) > 0
    assert all(c.temporal_observation_id is not None for c in to_claims)

    # Verify source SHA-256 unchanged and ProcessingLog created
    assert calculate_sha256(get_evidence_file_path(ev_img)) == disk_sha_before
    plogs = (
        db_session.query(ProcessingLog)
        .filter(ProcessingLog.evidence_id == ev_img.id, ProcessingLog.processing_stage == "claim_extraction")
        .all()
    )
    assert len(plogs) == 1 and plogs[0].status == "success"

    # Re-run extraction: Idempotency check
    res2 = extract_case_claims_endpoint(case_id=case.id, payload=None, db=db_session)
    assert res2.newly_extracted_claims == 0
    assert res2.preserved_existing_machine_claims == res1.newly_extracted_claims


def test_missing_and_malformed_metadata_does_not_fabricate_claims(db_session: Session):
    case = _new_case(db_session, "MALFORMED")

    ev = _ingest(
        db=db_session,
        case_id=case.id,
        filename="weird.jpg",
        content=b"\xff\xd8\xff\xe0malformed-jpeg-payload",
        content_type="image/jpeg",
        acquisition_method="manual_upload",
    )
    # Create malformed/sparse ExtractedFeature
    ef = ExtractedFeature(
        evidence_id=ev.id,
        modality="image",
        extracted_features={
            "camera": {"make": None, "model": "   "},
            "gps": {"latitude": "bad", "longitude": None},
            "temporal": {"capture_date": ""},
        },
        extraction_status="partial",
        extractor_service="malformed_test",
    )
    db_session.add(ef)
    db_session.commit()

    counts = extract_evidence_claims(db_session, ev)
    # Only provenance claims (acquisition, integrity_status, ingestion custody step), zero fabricated image claims
    claims = db_session.query(EvidenceClaim).filter(EvidenceClaim.evidence_id == ev.id).all()
    assert counts["newly_created"] == 3
    assert len(claims) == 3
    assert all(c.modality == "provenance" for c in claims)


# =============================================================================
# 3. MANUAL INVESTIGATOR CLAIMS TESTS
# =============================================================================


def test_manual_claims_attribution_preservation_and_validation(db_session: Session):
    case_a = _new_case(db_session, "MAN-A")
    case_b = _new_case(db_session, "MAN-B")

    ev_a1 = _ingest(
        db=db_session,
        case_id=case_a.id,
        filename="log1.log",
        content=b'{"timestamp": "2025-07-02T09:00:00Z", "event": "boot"}',
        content_type="text/plain",
        acquisition_method="live_capture",
    )
    ev_a2 = _ingest(
        db=db_session,
        case_id=case_a.id,
        filename="log2.log",
        content=b'{"timestamp": "2025-07-02T09:05:00Z", "event": "shutdown"}',
        content_type="text/plain",
        acquisition_method="live_capture",
    )
    ev_b1 = _ingest(
        db=db_session,
        case_id=case_b.id,
        filename="other.log",
        content=b"dummy",
        content_type="text/plain",
        acquisition_method="live_capture",
    )
    run_feature_extraction(ev_a1.id, db_session)
    extract_case_temporal_endpoint(case_id=case_a.id, payload=None, db=db_session)
    obs_a1 = db_session.query(TemporalObservation).filter(TemporalObservation.evidence_id == ev_a1.id).first()
    assert obs_a1 is not None

    # Schema rejects missing or blank investigator_attribution or claim_text
    with pytest.raises(ValidationError):
        ManualClaimCreate(
            evidence_id=ev_a1.id,
            claim_text="Device was powered off by suspect.",
            investigator_attribution="   ",
        )
    with pytest.raises(ValidationError):
        ManualClaimCreate(
            evidence_id=ev_a1.id,
            claim_text="   ",
            investigator_attribution="Det. Rivera",
        )

    # Create manual claim via endpoint (starts UNVERIFIED; defaults to 0.5 prior if omitted)
    payload = ManualClaimCreate(
        evidence_id=ev_a1.id,
        claim_text="Custodian stated workstation remained offline during 09:00-10:00 UTC.",
        modality="manual",
        claim_type="negation_assertion",
        subject="workstation-01",
        predicate="remained_offline",
        object_value="false",
        polarity="negative",
        event_reference="custodian_interview_1",
        entities_json=["workstation-01", "Custodian A"],
        temporal_observation_id=obs_a1.id,
        investigator_attribution="Det. S. Rivera (#441)",
    )
    created = create_manual_claim_endpoint(case_id=case_a.id, payload=payload, db=db_session)
    assert created.claim_origin == "investigator_entered"
    assert created.verification_status == "UNVERIFIED"
    assert created.extraction_confidence is None
    assert created.analyst_assessed_reliability is None
    assert created.confidence_score is None
    assert created.attribution_authenticated is False
    assert created.investigator_attribution == "Det. S. Rivera (#441)"
    assert created.polarity == "negative"

    # ProcessingLog recorded
    man_log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == ev_a1.id,
            ProcessingLog.processing_stage == "manual_claim_entry",
        )
        .first()
    )
    assert man_log is not None and man_log.status == "success"

    # Machine extraction preserves manual claim untouched
    ext1 = extract_case_claims_endpoint(case_id=case_a.id, payload=ClaimExtractRequest(evidence_ids=[ev_a1.id]), db=db_session)
    assert ext1.preserved_manual_claims == 1
    ext2 = extract_case_claims_endpoint(case_id=case_a.id, payload=ClaimExtractRequest(evidence_ids=[ev_a1.id]), db=db_session)
    assert ext2.newly_extracted_claims == 0
    assert ext2.preserved_manual_claims == 1

    fetched = get_case_claim_endpoint(case_id=case_a.id, claim_id=created.id, db=db_session)
    assert fetched.claim_text == payload.claim_text
    assert fetched.investigator_attribution == "Det. S. Rivera (#441)"

    # Cross-case evidence_id in manual claim raises HTTP 404
    with pytest.raises(HTTPException) as exc_ev:
        create_manual_claim_endpoint(
            case_id=case_a.id,
            payload=ManualClaimCreate(
                evidence_id=ev_b1.id,
                claim_text="Cross case evidence ref",
                investigator_attribution="Det. Rivera",
            ),
            db=db_session,
        )
    assert exc_ev.value.status_code == 404

    # Temporal observation belonging to ev_a1 linked to ev_a2 raises HTTP 400
    with pytest.raises(HTTPException) as exc_to:
        create_manual_claim_endpoint(
            case_id=case_a.id,
            payload=ManualClaimCreate(
                evidence_id=ev_a2.id,
                claim_text="Mismatched obs",
                temporal_observation_id=obs_a1.id,
                investigator_attribution="Det. Rivera",
            ),
            db=db_session,
        )
    assert exc_to.value.status_code == 400


# =============================================================================
# 4. API CONTRACT, PAGINATION, ISOLATION & ROLLBACK TESTS
# =============================================================================


def test_api_routes_pagination_case_isolation_and_rollback(db_session: Session):
    # Verify both /api and /api/v1 OpenAPI route mounts
    paths = app.openapi()["paths"]
    for prefix in ("/api", "/api/v1"):
        assert f"{prefix}/cases/{{case_id}}/claims/extract" in paths
        assert "post" in paths[f"{prefix}/cases/{{case_id}}/claims/extract"]
        assert f"{prefix}/cases/{{case_id}}/claims" in paths
        assert "post" in paths[f"{prefix}/cases/{{case_id}}/claims"]
        assert "get" in paths[f"{prefix}/cases/{{case_id}}/claims"]
        assert f"{prefix}/cases/{{case_id}}/claims/{{claim_id}}" in paths
        assert "get" in paths[f"{prefix}/cases/{{case_id}}/claims/{{claim_id}}"]

    case_1 = _new_case(db_session, "API-1")
    case_2 = _new_case(db_session, "API-2")
    ev_1 = _ingest(
        db=db_session,
        case_id=case_1.id,
        filename="api1.log",
        content=b'{"timestamp": "2025-07-03T12:00:00Z", "event": "e1"}',
        content_type="text/plain",
        acquisition_method="api_test",
    )
    ev_2 = _ingest(
        db=db_session,
        case_id=case_2.id,
        filename="api2.log",
        content=b'{"timestamp": "2025-07-03T12:05:00Z", "event": "e2"}',
        content_type="text/plain",
        acquisition_method="api_test",
    )
    run_feature_extraction(ev_1.id, db_session)
    run_feature_extraction(ev_2.id, db_session)
    extract_case_claims_endpoint(case_id=case_1.id, payload=None, db=db_session)
    extract_case_claims_endpoint(case_id=case_2.id, payload=None, db=db_session)

    # Missing case_id -> 404 across endpoints
    with pytest.raises(HTTPException) as exc1:
        extract_case_claims_endpoint(case_id=9999999, payload=None, db=db_session)
    assert exc1.value.status_code == 404

    with pytest.raises(HTTPException) as exc2:
        list_case_claims_endpoint(case_id=9999999, db=db_session)
    assert exc2.value.status_code == 404

    with pytest.raises(HTTPException) as exc3:
        get_case_claim_endpoint(case_id=9999999, claim_id=1, db=db_session)
    assert exc3.value.status_code == 404

    # Pagination & filtering + strict case isolation
    page1 = list_case_claims_endpoint(case_id=case_1.id, skip=0, limit=2, db=db_session)
    page2 = list_case_claims_endpoint(case_id=case_1.id, skip=2, limit=2, db=db_session)
    assert page1.total >= 3
    assert len(page1.items) == 2
    assert all(item.case_id == case_1.id for item in page1.items)
    assert page1.items[0].id != page2.items[0].id

    # Invalid pagination bounds -> 422
    with pytest.raises(HTTPException) as exc_pg:
        list_case_claims_endpoint(case_id=case_1.id, skip=-1, limit=10, db=db_session)
    assert exc_pg.value.status_code == 422
    with pytest.raises(HTTPException) as exc_lim:
        list_case_claims_endpoint(case_id=case_1.id, skip=0, limit=201, db=db_session)
    assert exc_lim.value.status_code == 422

    # Cross-case claim access -> 404
    case2_list = list_case_claims_endpoint(case_id=case_2.id, db=db_session)
    case2_claim_id = case2_list.items[0].id
    with pytest.raises(HTTPException) as exc_cross:
        get_case_claim_endpoint(case_id=case_1.id, claim_id=case2_claim_id, db=db_session)
    assert exc_cross.value.status_code == 404

    # Cross-case evidence_id filter in list -> 404
    with pytest.raises(HTTPException) as exc_ev_filter:
        list_case_claims_endpoint(case_id=case_1.id, evidence_id=ev_2.id, db=db_session)
    assert exc_ev_filter.value.status_code == 404

    # Rollback behavior on simulated DB failure during manual claim creation
    before_count = db_session.query(EvidenceClaim).filter(EvidenceClaim.case_id == case_1.id).count()
    with patch.object(db_session, "commit", side_effect=SQLAlchemyError("simulated commit failure")):
        with pytest.raises(SQLAlchemyError):
            create_manual_claim(
                db=db_session,
                case_id=case_1.id,
                evidence_id=ev_1.id,
                claim_text="Should roll back completely",
                modality="manual",
                claim_type="event_assertion",
                investigator_attribution="Det. Rollback",
            )
    after_count = db_session.query(EvidenceClaim).filter(EvidenceClaim.case_id == case_1.id).count()
    assert after_count == before_count
