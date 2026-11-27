"""Comprehensive test suite for the Evidence Ingestion Engine, Models, and Endpoint Handlers."""

import io
import shutil
import tempfile
from pathlib import Path
from fastapi import HTTPException, UploadFile
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.v1.endpoints.cases import (
    create_case,
    get_case,
    list_case_evidence,
    list_cases,
    upload_evidence,
    upload_evidence_bulk,
)
from app.api.v1.endpoints.evidence import (
    download_evidence_file,
    get_evidence,
    get_evidence_metadata,
    get_evidence_provenance,
    verify_evidence_integrity,
)
from app.core.config import settings
from app.core.database import Base
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.schemas.case import CaseCreate
from app.services.file_validator import ValidationError, validate_file_metadata, verify_file_signature
from app.services.hasher import calculate_sha256, verify_file_hash


@pytest.fixture(scope="module")
def test_setup():
    temp_dir = tempfile.mkdtemp()
    temp_db_path = Path(temp_dir) / "test_forensics.db"
    test_db_url = f"sqlite:///{temp_db_path}"

    test_engine = create_engine(test_db_url, connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    # Initialize schema
    Base.metadata.create_all(bind=test_engine)

    test_upload_dir = Path(temp_dir) / "uploads"
    test_upload_dir.mkdir(parents=True, exist_ok=True)
    orig_upload = settings.UPLOAD_DIR
    settings.UPLOAD_DIR = str(test_upload_dir)

    yield {"session_maker": TestingSession, "upload_dir": test_upload_dir}

    settings.UPLOAD_DIR = orig_upload
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def db(test_setup):
    session = test_setup["session_maker"]()
    try:
        yield session
    finally:
        session.close()


VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Title (Forensic Audit) >>\nendobj\ntrailer\n<< >>\n%%EOF"
VALID_TXT = b"2026-11-24 10:00:00 [AUDIT] System initialized.\n2026-11-24 10:05:00 [AUTH] User login.\n"


def test_create_case_endpoint(db):
    """Test Case creation endpoint handler."""
    case_in = CaseCreate(
        case_name="Financial Cyber Investigation",
        case_number="CASE-TEST-2026",
        description="Investigation into unauthorized transfer records.",
    )
    result = create_case(case_in=case_in, db=db)
    assert result.id is not None
    assert result.case_number == "CASE-TEST-2026"
    assert result.case_name == "Financial Cyber Investigation"

    # Duplicate case number must raise 400
    with pytest.raises(HTTPException) as exc:
        create_case(case_in=case_in, db=db)
    assert exc.value.status_code == 400


def test_list_and_get_case_endpoints(db):
    """Test listing cases and fetching case details."""
    cases = list_cases(skip=0, limit=10, db=db)
    assert len(cases) >= 1
    target_id = cases[0]["id"]

    case_detail = get_case(case_id=target_id, db=db)
    assert case_detail.id == target_id
    assert case_detail.case_name == "Financial Cyber Investigation"

    # Missing case raises 404
    with pytest.raises(HTTPException) as exc:
        get_case(case_id=99999, db=db)
    assert exc.value.status_code == 404


def test_upload_image_evidence_endpoint(db):
    """Test uploading valid PNG evidence via upload_evidence endpoint."""
    case = db.query(Case).first()
    assert case is not None

    upload_file = UploadFile(
        file=io.BytesIO(VALID_PNG),
        filename="evidence_camera_01.png",
        headers={"content-type": "image/png"},
    )

    evidence = upload_evidence(
        case_id=case.id,
        file=upload_file,
        source_device="Sony Alpha 7",
        acquisition_method="seized_sd_card",
        source_description="Vault camera snapshot",
        db=db,
    )

    assert evidence.id is not None
    assert evidence.case_id == case.id
    assert evidence.file_type == "IMAGE"
    assert evidence.original_filename == "evidence_camera_01.png"
    assert len(evidence.sha256_hash) == 64
    assert evidence.source_device == "Sony Alpha 7"
    assert evidence.extracted_metadata.get("width") == 1
    assert evidence.extracted_metadata.get("height") == 1


def test_upload_pdf_evidence_endpoint(db):
    """Test uploading a valid PDF document."""
    case = db.query(Case).first()
    upload_file = UploadFile(
        file=io.BytesIO(VALID_PDF),
        filename="subpoena_record.pdf",
        headers={"content-type": "application/pdf"},
    )

    evidence = upload_evidence(
        case_id=case.id,
        file=upload_file,
        source_device="Legal Archive",
        db=db,
    )

    assert evidence.file_type == "DOCUMENT"
    assert evidence.mime_type == "application/pdf"
    assert "pdf_header" in evidence.extracted_metadata


def test_bulk_upload_endpoint(db):
    """Test bulk evidence ingestion."""
    case = db.query(Case).first()
    files = [
        UploadFile(file=io.BytesIO(VALID_TXT), filename="server_syslog.log", headers={"content-type": "text/plain"}),
        UploadFile(file=io.BytesIO(VALID_PNG), filename="screenshot_terminal.png", headers={"content-type": "image/png"}),
    ]

    results = upload_evidence_bulk(case_id=case.id, files=files, db=db)
    assert len(results) == 2
    types = {r.file_type for r in results}
    assert "LOG" in types
    assert "IMAGE" in types


def test_unsupported_file_rejection(db):
    """Test rejection of unsupported file types (e.g. .exe)."""
    case = db.query(Case).first()
    bad_file = UploadFile(
        file=io.BytesIO(b"MZ\x90\x00executable binary"),
        filename="rootkit.exe",
    )
    with pytest.raises(HTTPException) as exc:
        upload_evidence(case_id=case.id, file=bad_file, db=db)
    assert exc.value.status_code == 400
    assert "Unsupported file extension" in exc.value.detail


def test_signature_mismatch_rejection(db):
    """Test rejection when file extension does not match magic byte signature."""
    case = db.query(Case).first()
    tampered_file = UploadFile(
        file=io.BytesIO(b"Plain text masquerading as PNG"),
        filename="trojan.png",
    )
    with pytest.raises(HTTPException) as exc:
        upload_evidence(case_id=case.id, file=tampered_file, db=db)
    assert exc.value.status_code == 400
    assert "does not match expected signature" in exc.value.detail


def test_missing_case_rejection(db):
    """Test rejection when uploading to a non-existent case ID."""
    good_file = UploadFile(
        file=io.BytesIO(VALID_PNG),
        filename="photo.png",
    )
    with pytest.raises(HTTPException) as exc:
        upload_evidence(case_id=98765, file=good_file, db=db)
    assert exc.value.status_code == 400
    assert "Case ID 98765 not found" in exc.value.detail


def test_oversized_file_rejection():
    """Test rejection when file exceeds MAX_FILE_SIZE_BYTES limit."""
    with pytest.raises(ValidationError) as exc:
        validate_file_metadata("huge.png", VALID_PNG, file_size=settings.MAX_FILE_SIZE_BYTES + 5000)
    assert "exceeds maximum limit" in str(exc.value)


def test_verify_evidence_integrity(db):
    """Test recalculating SHA-256 and verifying cryptographic integrity."""
    evidence = db.query(Evidence).first()
    assert evidence is not None

    verification = verify_evidence_integrity(evidence_id=evidence.id, db=db)
    assert verification.matches is True
    assert verification.integrity_status == "verified"
    assert verification.recalculated_sha256 == evidence.sha256_hash


def test_metadata_and_provenance_endpoints(db):
    """Test metadata and provenance inspection endpoints."""
    evidence = db.query(Evidence).first()
    assert evidence is not None

    meta = get_evidence_metadata(evidence_id=evidence.id, db=db)
    assert meta["evidence_id"] == evidence.id
    assert "metadata" in meta
    assert meta["sha256_hash"] == evidence.sha256_hash

    prov = get_evidence_provenance(evidence_id=evidence.id, db=db)
    assert prov.evidence_id == evidence.id
    assert prov.integrity_status == "verified"
    assert len(prov.transformation_history) >= 1


def test_download_endpoint(db):
    """Test downloading the raw stored evidence file."""
    evidence = db.query(Evidence).first()
    assert evidence is not None

    file_resp = download_evidence_file(evidence_id=evidence.id, db=db)
    assert Path(file_resp.path).exists()
    assert file_resp.filename == evidence.original_filename


def test_database_relationships(db):
    """Verify cascading relations between Case, Evidence, Provenance, and ProcessingLogs."""
    case = db.query(Case).first()
    assert case is not None
    assert len(case.evidence_items) >= 2

    evidence_item = case.evidence_items[0]
    assert evidence_item.provenance is not None
    assert evidence_item.provenance.evidence_id == evidence_item.id
    assert len(evidence_item.processing_logs) >= 5

    # Check that audit logs were populated for each stage
    stages = {log.processing_stage for log in evidence_item.processing_logs}
    assert "file_validation" in stages
    assert "storage" in stages
    assert "cryptographic_hash" in stages
    assert "metadata_extraction" in stages
    assert "provenance_registration" in stages
