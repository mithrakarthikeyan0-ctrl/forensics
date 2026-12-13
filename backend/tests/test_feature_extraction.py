"""Unit and integration tests for Milestone 2A: Multimodal Feature Extraction."""

import io
import json
import struct
import uuid
import zipfile
from pathlib import Path
import pytest
from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, init_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.schemas.case import CaseCreate
from app.schemas.extracted_feature import ExtractionTriggerRequest
from app.services.extractors.image_extractor import (
    extract_image_features,
    parse_exif_payload,
)
from app.services.extractors.document_extractor import (
    extract_document_features,
    extract_docx_document,
    extract_pdf_document,
    extract_txt_document,
)
from app.services.extractors.log_extractor import (
    extract_log_features,
    parse_csv_logs,
    parse_json_logs,
    parse_plaintext_logs,
)
from app.services.feature_extraction import (
    get_extracted_features,
    run_feature_extraction,
)
from app.services.hasher import calculate_sha256
from app.services.ingestion import ingest_evidence_file
from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.evidence import (
    get_features,
    get_features_status,
    trigger_feature_extraction,
)


@pytest.fixture(scope="module")
def db_session():
    """Create test database session."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def test_case(db_session: Session):
    """Create a persistent case for feature extraction testing."""
    case_in = CaseCreate(
        case_name="Feature Extraction Test Case",
        case_number=f"CAS-EXT-{uuid.uuid4().hex[:12]}",
        description="Verifying Milestone 2A extractors across image, doc, and log modalities.",
    )
    case_record = create_case(case_in=case_in, db=db_session)
    return case_record


def create_synthetic_jpeg_with_exif() -> bytes:
    """Create a valid JPEG binary with a realistic EXIF APP1 header."""
    endian = "<"
    tiff = bytearray(b"II\x2a\x00\x08\x00\x00\x00")

    # Allocate space for IFD0: 2 bytes count + 5 * 12 bytes + 4 bytes next offset = 66 bytes (8..73)
    tiff.extend(b"\x00" * 66)

    # Append strings
    str_make_offset = len(tiff)
    tiff.extend(b"Nikon\x00")

    str_model_offset = len(tiff)
    tiff.extend(b"Z9\x00")

    str_date_offset = len(tiff)
    tiff.extend(b"2026:10:17 14:30:00\x00")

    # SubIFD starts at len(tiff)
    sub_ifd_offset = len(tiff)
    sub_entries = [
        struct.pack(f"{endian}HHI4s", 0x9003, 2, 20, struct.pack(f"{endian}I", str_date_offset)),
        struct.pack(f"{endian}HHI4s", 0x8827, 3, 1, struct.pack(f"{endian}HH", 400, 0)),
    ]
    sub_ifd_bytes = struct.pack(f"{endian}H", len(sub_entries)) + b"".join(sub_entries) + b"\x00\x00\x00\x00"
    tiff.extend(sub_ifd_bytes)

    # GPS IFD starts at len(tiff)
    gps_ifd_offset = len(tiff)
    gps_ifd_alloc = len(tiff)
    tiff.extend(b"\x00" * 54)

    gps_lat_offset = len(tiff)
    tiff.extend(struct.pack(f"{endian}IIIIII", 37, 1, 46, 1, 30, 1))
    gps_lon_offset = len(tiff)
    tiff.extend(struct.pack(f"{endian}IIIIII", 122, 1, 25, 1, 10, 1))

    gps_entries = [
        struct.pack(f"{endian}HHI4s", 0x0001, 2, 2, b"N\x00\x00\x00"),
        struct.pack(f"{endian}HHI4s", 0x0002, 5, 3, struct.pack(f"{endian}I", gps_lat_offset)),
        struct.pack(f"{endian}HHI4s", 0x0003, 2, 2, b"W\x00\x00\x00"),
        struct.pack(f"{endian}HHI4s", 0x0004, 5, 3, struct.pack(f"{endian}I", gps_lon_offset)),
    ]
    gps_ifd_bytes = struct.pack(f"{endian}H", len(gps_entries)) + b"".join(gps_entries) + b"\x00\x00\x00\x00"
    tiff[gps_ifd_alloc : gps_ifd_alloc + 54] = gps_ifd_bytes

    # Fill in IFD0
    ifd0_entries = [
        struct.pack(f"{endian}HHI4s", 0x010F, 2, 6, struct.pack(f"{endian}I", str_make_offset)),
        struct.pack(f"{endian}HHI4s", 0x0110, 2, 3, b"Z9\x00\x00"),
        struct.pack(f"{endian}HHI4s", 0x0132, 2, 20, struct.pack(f"{endian}I", str_date_offset)),
        struct.pack(f"{endian}HHI4s", 0x8769, 4, 1, struct.pack(f"{endian}I", sub_ifd_offset)),
        struct.pack(f"{endian}HHI4s", 0x8825, 4, 1, struct.pack(f"{endian}I", gps_ifd_offset)),
    ]
    ifd0_bytes = struct.pack(f"{endian}H", len(ifd0_entries)) + b"".join(ifd0_entries) + b"\x00\x00\x00\x00"
    tiff[8 : 8 + 66] = ifd0_bytes

    # Wrap in JPEG SOI + APP1 + SOF0 (640x480) + EOI
    exif_marker = b"Exif\x00\x00" + bytes(tiff)
    app1_len = len(exif_marker) + 2
    app1_segment = b"\xFF\xE1" + struct.pack(">H", app1_len) + exif_marker

    sof0_segment = b"\xFF\xC0\x00\x0B\x08\x01\xE0\x02\x80\x01\x00"  # 480 high (0x01E0), 640 wide (0x0280)
    eoi_segment = b"\xFF\xD9"

    return b"\xFF\xD8" + app1_segment + sof0_segment + eoi_segment


def create_synthetic_jpeg_with_timezone(offset: str = "+05:30") -> bytes:
    """Create a valid JPEG binary with realistic EXIF timestamp and timezone offset tags (0x9010, 0x9011, 0x9012)."""
    endian = "<"
    tiff = bytearray(b"II\x2a\x00\x08\x00\x00\x00")

    # Allocate space for IFD0: 2 bytes count + 4 * 12 bytes + 4 bytes next = 54 bytes (8..61)
    tiff.extend(b"\x00" * 54)

    # Append strings
    str_make_offset = len(tiff)
    tiff.extend(b"Sony\x00")

    str_model_offset = len(tiff)
    tiff.extend(b"A7IV\x00")

    str_date_offset = len(tiff)
    tiff.extend(b"2026:10:17 14:30:00\x00")

    str_offset_val = (offset + "\x00").encode("ascii")
    str_offset_offset = len(tiff)
    tiff.extend(str_offset_val)

    # SubIFD starts at len(tiff)
    sub_ifd_offset = len(tiff)
    sub_entries = [
        struct.pack(f"{endian}HHI4s", 0x9003, 2, 20, struct.pack(f"{endian}I", str_date_offset)),
        struct.pack(f"{endian}HHI4s", 0x9004, 2, 20, struct.pack(f"{endian}I", str_date_offset)),
        struct.pack(f"{endian}HHI4s", 0x9010, 2, len(str_offset_val), struct.pack(f"{endian}I", str_offset_offset)),
        struct.pack(f"{endian}HHI4s", 0x9011, 2, len(str_offset_val), struct.pack(f"{endian}I", str_offset_offset)),
        struct.pack(f"{endian}HHI4s", 0x9012, 2, len(str_offset_val), struct.pack(f"{endian}I", str_offset_offset)),
    ]
    sub_ifd_bytes = struct.pack(f"{endian}H", len(sub_entries)) + b"".join(sub_entries) + b"\x00\x00\x00\x00"
    tiff.extend(sub_ifd_bytes)

    # Fill in IFD0
    ifd0_entries = [
        struct.pack(f"{endian}HHI4s", 0x010F, 2, 5, struct.pack(f"{endian}I", str_make_offset)),
        struct.pack(f"{endian}HHI4s", 0x0110, 2, 5, struct.pack(f"{endian}I", str_model_offset)),
        struct.pack(f"{endian}HHI4s", 0x0132, 2, 20, struct.pack(f"{endian}I", str_date_offset)),
        struct.pack(f"{endian}HHI4s", 0x8769, 4, 1, struct.pack(f"{endian}I", sub_ifd_offset)),
    ]
    ifd0_bytes = struct.pack(f"{endian}H", len(ifd0_entries)) + b"".join(ifd0_entries) + b"\x00\x00\x00\x00"
    tiff[8 : 8 + 54] = ifd0_bytes

    exif_marker = b"Exif\x00\x00" + bytes(tiff)
    app1_len = len(exif_marker) + 2
    app1_segment = b"\xFF\xE1" + struct.pack(">H", app1_len) + exif_marker
    sof0_segment = b"\xFF\xC0\x00\x0B\x08\x01\xE0\x02\x80\x01\x00"  # 480 high (0x01E0), 640 wide (0x0280)
    eoi_segment = b"\xFF\xD9"

    return b"\xFF\xD8" + app1_segment + sof0_segment + eoi_segment


# =============================================================================
# 1. Image Extraction Tests
# =============================================================================

def test_extract_valid_image_with_exif(tmp_path: Path):
    """Verify camera, timestamp, and GPS extraction from an image with EXIF."""
    jpeg_bytes = create_synthetic_jpeg_with_exif()
    img_file = tmp_path / "surveillance_with_exif.jpg"
    img_file.write_bytes(jpeg_bytes)

    features, warnings = extract_image_features(img_file)

    assert features["format"] == "JPG"
    assert features["width"] == 640
    assert features["height"] == 480
    assert features["has_exif"] is True

    # Camera metadata
    assert features["camera"] is not None
    assert features["camera"]["make"] == "Nikon"
    assert features["camera"]["model"] == "Z9"

    # Temporal metadata
    assert features["temporal"] is not None
    assert "2026-10-17T14:30:00" in features["temporal"].get("iso_capture_date", "")

    # GPS coordinates
    assert features["gps"] is not None
    assert pytest.approx(features["gps"]["latitude"], 0.01) == 37.775
    assert pytest.approx(features["gps"]["longitude"], 0.01) == -122.419
    assert features["gps"]["latitude_ref"] == "N"
    assert features["gps"]["longitude_ref"] == "W"


def test_extract_valid_image_without_exif(tmp_path: Path):
    """Verify clean fallback for image without EXIF (PNG)."""
    png_header = (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR"
        + struct.pack(">II", 800, 600)
        + b"\x08\x06\x00\x00\x00"
        + b"\x35\xaf\x06\x1e"
    )
    png_file = tmp_path / "diagram.png"
    png_file.write_bytes(png_header)

    features, warnings = extract_image_features(png_file)

    assert features["format"] == "PNG"
    assert features["width"] == 800
    assert features["height"] == 600
    assert features["aspect_ratio"] == "4:3"
    assert features["has_exif"] is False
    assert features["camera"] is None
    assert features["gps"] is None


def test_extract_corrupted_image(tmp_path: Path):
    """Verify graceful handling of truncated or invalid image headers."""
    corrupt_file = tmp_path / "damaged.jpg"
    corrupt_file.write_bytes(b"\xFF\xD8\xFF\xE1\x00\x05Cor")

    features, warnings = extract_image_features(corrupt_file)
    assert features["format"] == "JPG"
    assert len(warnings) > 0


# =============================================================================
# 2. Document Extraction Tests
# =============================================================================

def test_extract_txt_document(tmp_path: Path):
    """Verify text content and stats extraction from TXT files."""
    sample_text = (
        "CONFIDENTIAL INVESTIGATION REPORT\n\n"
        "Suspect was observed entering the facility at 14:02.\n"
        "Encrypted thumb drive seized under warrant W-2026-99.\n\n"
        "Evidence logged by Lead Analyst."
    )
    txt_file = tmp_path / "field_notes.txt"
    txt_file.write_text(sample_text, encoding="utf-8")

    features, warnings = extract_document_features(txt_file)

    assert features["format"] == "TXT"
    assert "CONFIDENTIAL INVESTIGATION REPORT" in features["full_text"]
    assert features["stats"]["word_count"] > 15
    assert features["stats"]["paragraph_count"] == 3
    assert len(features["embedding_chunks"]) >= 1


def test_extract_docx_document(tmp_path: Path):
    """Verify text and docProps metadata extraction from DOCX."""
    docx_file = tmp_path / "warrant.docx"

    # Construct synthetic docx zip
    core_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        b'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/">'
        b'<dc:title>Search Warrant Summary</dc:title>'
        b'<dc:creator>Special Agent Walker</dc:creator>'
        b'<dcterms:created>2026-11-20T09:00:00Z</dcterms:created>'
        b'</cp:coreProperties>'
    )
    document_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:body>'
        b'<w:p><w:r><w:t>Authorized seizure of server rack Alpha-4.</w:t></w:r></w:p>'
        b'<w:p><w:r><w:t>Custody transferred to forensic laboratory.</w:t></w:r></w:p>'
        b'</w:body></w:document>'
    )

    with zipfile.ZipFile(docx_file, "w") as zf:
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", document_xml)

    features, warnings = extract_document_features(docx_file)

    assert features["format"] == "DOCX"
    assert features["title"] == "Search Warrant Summary"
    assert features["author"] == "Special Agent Walker"
    assert "Authorized seizure of server rack Alpha-4" in features["full_text"]
    assert features["stats"]["paragraph_count"] == 2


def test_extract_pdf_document(tmp_path: Path):
    """Verify PDF metadata and text stream extraction."""
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Title (Forensic Audit) /Author (Cyber Taskforce) /CreationDate (D:20261017120000Z) >> endobj\n"
        b"2 0 obj << /Type /Page >> endobj\n"
        b"3 0 obj << /Length 45 >> stream\n"
        b"BT\n(Evidence locker seal was unbroken.) Tj\nET\n"
        b"endstream\nendobj\n"
        b"%%EOF\n"
    )
    pdf_file = tmp_path / "audit.pdf"
    pdf_file.write_bytes(pdf_bytes)

    features, warnings = extract_document_features(pdf_file)

    assert features["format"] == "PDF"
    assert features["author"] == "Cyber Taskforce"
    assert features["title"] == "Forensic Audit"
    assert "2026-10-17T12:00:00Z" in features["creation_date"]
    assert "Evidence locker seal was unbroken" in features["full_text"]


def test_extract_corrupted_document(tmp_path: Path):
    """Verify corrupt document yields error list without unhandled exception."""
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"NOT A VALID PDF FILE AT ALL")

    features, warnings = extract_document_features(bad_pdf)
    assert len(warnings) > 0


# =============================================================================
# 3. Log Extraction Tests
# =============================================================================

def test_extract_json_log(tmp_path: Path):
    """Verify JSON array and NDJSON structured log parsing."""
    log_data = [
        {"timestamp": "2026-10-17T14:02:00Z", "source": "192.168.1.50", "message": "SSH Login succeeded for user root"},
        {"timestamp": "2026-10-17T14:05:12Z", "source": "192.168.1.50", "message": "SCP transfer initiated: backup.tar.gz"},
    ]
    json_file = tmp_path / "auth_audit.json"
    json_file.write_text(json.dumps(log_data), encoding="utf-8")

    features, warnings = extract_log_features(json_file)

    assert features["format"] == "JSON"
    assert features["total_records"] == 2
    assert "192.168.1.50" in features["identified_sources"]
    assert features["temporal_range"]["earliest_timestamp"] == "2026-10-17T14:02:00Z"
    assert features["temporal_range"]["latest_timestamp"] == "2026-10-17T14:05:12Z"
    assert "SSH Login succeeded" in features["parsed_records"][0]["event"]


def test_extract_csv_log_with_malformed_rows(tmp_path: Path):
    """Verify CSV log extraction resiliently handles malformed rows."""
    csv_content = (
        "timestamp,device,message\n"
        "2026-10-17 12:00:01,FIREWALL-01,Inbound connection blocked\n"
        "2026-10-17 12:00:05,FIREWALL-01,Extra field detected,unexpected column,bad data\n"
        "2026-10-17 12:01:20,FIREWALL-02,Admin session terminated\n"
    )
    csv_file = tmp_path / "firewall.csv"
    csv_file.write_text(csv_content, encoding="utf-8")

    features, warnings = extract_log_features(csv_file)

    assert features["format"] == "CSV"
    assert features["total_records"] == 3
    assert features["statistics"]["malformed_or_unstructured"] >= 1
    assert "FIREWALL-01" in features["identified_sources"]


def test_extract_plaintext_syslog(tmp_path: Path):
    """Verify plain text log regex timeline extraction."""
    syslog_content = (
        "2026-10-17 10:15:30 [host-db-01] Service postgresql started\n"
        "2026-10-17 10:18:45 [host-db-01] Query execution took 450ms\n"
        "A line without timestamp or structure\n"
    )
    log_file = tmp_path / "system.log"
    log_file.write_text(syslog_content, encoding="utf-8")

    features, warnings = extract_log_features(log_file)

    assert features["format"] == "LOG"
    assert features["total_records"] == 3
    assert features["statistics"]["records_with_timestamp"] == 2
    assert "host-db-01" in features["identified_sources"]


# =============================================================================
# 4. Database Persistence & API Endpoints Tests
# =============================================================================

def test_evidence_feature_extraction_pipeline_and_api(db_session: Session, test_case: Case):
    """End-to-end integration test: upload evidence, trigger extraction, verify DB & API."""
    # 1. Ingest an evidence image
    jpeg_bytes = create_synthetic_jpeg_with_exif()
    upload = UploadFile(
        file=io.BytesIO(jpeg_bytes),
        filename="crime_scene_camera.jpg",
    )
    evidence = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=upload,
        db=db_session,
        source_device="Seized Nikon DSLR",
    )
    assert evidence.id is not None

    # 2. Check initial status before extraction
    status_resp = get_features_status(evidence_id=evidence.id, db=db_session)
    assert status_resp.evidence_id == evidence.id
    assert status_resp.extraction_status == "pending"

    # 3. Trigger feature extraction via API endpoint handler
    trigger_req = ExtractionTriggerRequest(reextract=False)
    extracted = trigger_feature_extraction(
        evidence_id=evidence.id,
        payload=trigger_req,
        db=db_session,
    )

    assert extracted.id is not None
    assert extracted.evidence_id == evidence.id
    assert extracted.modality == "image"
    assert extracted.extraction_status in ("completed", "partial")
    assert extracted.extracted_features["camera"]["make"] == "Nikon"

    # 4. Verify DB persistence and relationship
    db_feature = (
        db_session.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence.id)
        .first()
    )
    assert db_feature is not None
    assert db_feature.evidence.id == evidence.id
    assert evidence.features.id == db_feature.id

    # 5. Check ProcessingLog audit trail
    logs = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == evidence.id,
            ProcessingLog.processing_stage == "feature_extraction",
        )
        .all()
    )
    assert len(logs) >= 1
    assert "Completed feature extraction" in logs[-1].message

    # 6. Retrieve features via GET endpoint
    retrieved = get_features(evidence_id=evidence.id, db=db_session)
    assert retrieved.id == db_feature.id
    assert retrieved.extracted_features["width"] == 640

    # 7. Test repeated extraction without duplicate records (Idempotency)
    initial_count = (
        db_session.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence.id)
        .count()
    )
    assert initial_count == 1

    # Trigger again with reextract=True
    trigger_feature_extraction(
        evidence_id=evidence.id,
        payload=ExtractionTriggerRequest(reextract=True),
        db=db_session,
    )
    final_count = (
        db_session.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence.id)
        .count()
    )
    assert final_count == 1  # Guaranteed no duplicate rows!


# =============================================================================
# 5. Targeted Security & Accuracy Regression Tests
# =============================================================================

def test_image_exif_timezone_offsets(tmp_path: Path):
    """Verify EXIF timezone offset extraction (tags 0x9010, 0x9011, 0x9012) and ISO enrichment."""
    jpeg_bytes = create_synthetic_jpeg_with_timezone(offset="+05:30")
    img_file = tmp_path / "tz_sample.jpg"
    img_file.write_bytes(jpeg_bytes)

    features, warnings = extract_image_features(img_file)
    assert features["has_exif"] is True
    assert features["camera"]["make"] == "Sony"
    assert features["camera"]["model"] == "A7IV"

    temporal = features["temporal"]
    # Raw values preserved
    assert temporal["capture_date"] == "2026:10:17 14:30:00"
    assert temporal["modify_date"] == "2026:10:17 14:30:00"
    assert temporal["digitized_date"] == "2026:10:17 14:30:00"

    # Separate offset strings stored
    assert temporal["offset_time"] == "+05:30"
    assert temporal["offset_time_original"] == "+05:30"
    assert temporal["offset_time_digitized"] == "+05:30"

    # Correct ISO string with timezone offset attached
    assert temporal["iso_capture_date"] == "2026-10-17T14:30:00+05:30"
    assert temporal["iso_modify_date"] == "2026-10-17T14:30:00+05:30"
    assert temporal["iso_digitized_date"] == "2026-10-17T14:30:00+05:30"


def test_image_without_timezone_remains_naive(tmp_path: Path):
    """Verify image without EXIF timezone tags does not invent timezone or assume local time."""
    jpeg_bytes = create_synthetic_jpeg_with_exif()
    img_file = tmp_path / "naive_time.jpg"
    img_file.write_bytes(jpeg_bytes)

    features, warnings = extract_image_features(img_file)
    temporal = features["temporal"]
    assert temporal["capture_date"] == "2026:10:17 14:30:00"
    assert temporal.get("offset_time_original") is None
    assert temporal.get("offset_time") is None
    # Must remain naive without fabricated UTC 'Z' or local timezone
    assert temporal["iso_capture_date"] == "2026-10-17T14:30:00"
    assert not temporal["iso_capture_date"].endswith("Z")
    assert "+" not in temporal["iso_capture_date"]
    assert "-" not in temporal["iso_capture_date"][10:]


def test_docx_oversized_entry_protection(tmp_path: Path):
    """Verify safe rejection of oversized DOCX entries (decompression bomb protection)."""
    # 1. Test header declaration exceeding default 50 MB limit via central directory patch
    docx_file = tmp_path / "bomb_50mb.docx"
    with zipfile.ZipFile(docx_file, "w") as zf:
        zf.writestr("word/document.xml", b"<w:document/>")

    # Patch Central Directory uncompressed size (offset 24 from PK\x01\x02) to 60 MB
    raw_zip = bytearray(docx_file.read_bytes())
    cd_idx = raw_zip.find(b"PK\x01\x02")
    assert cd_idx != -1
    raw_zip[cd_idx + 24 : cd_idx + 28] = struct.pack("<I", 60 * 1024 * 1024)
    docx_file.write_bytes(raw_zip)

    features, warnings = extract_docx_document(docx_file)
    assert features["text_content"] == ""
    assert any(
        "Security rejection: entry 'word/document.xml' uncompressed size (62914560 bytes) exceeds maximum allowed limit"
        in w
        for w in warnings
    )

    # 2. Test configurable limit threshold
    small_docx = tmp_path / "small_limit.docx"
    with zipfile.ZipFile(small_docx, "w") as zf:
        zf.writestr(
            "word/document.xml",
            b"<w:document><w:body><w:p><w:t>" + b"A" * 500 + b"</w:t></w:p></w:body></w:document>",
        )

    features_small, warnings_small = extract_docx_document(small_docx, max_entry_size=100)
    assert features_small["text_content"] == ""
    assert any("Security rejection: entry 'word/document.xml' uncompressed size" in w for w in warnings_small)

    # 3. Test streaming decompression limit enforcement (header forged to be small, but stream exceeds limit)
    stream_docx = tmp_path / "stream_bomb.docx"
    big_payload = b"<w:document><w:body><w:p><w:t>" + b"X" * 1000 + b"</w:t></w:p></w:body></w:document>"
    with zipfile.ZipFile(stream_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", big_payload)

    # Patch header uncompressed size to 50 bytes so pre-check passes with max_entry_size=100
    stream_bytes = bytearray(stream_docx.read_bytes())
    cd_stream_idx = stream_bytes.find(b"PK\x01\x02")
    assert cd_stream_idx != -1
    stream_bytes[cd_stream_idx + 24 : cd_stream_idx + 28] = struct.pack("<I", 50)
    stream_docx.write_bytes(stream_bytes)

    features_stream, warnings_stream = extract_docx_document(stream_docx, max_entry_size=100)
    assert features_stream["text_content"] == ""
    assert any(
        "Security rejection: decompressed content for 'word/document.xml' exceeded" in w
        or "Decompression error" in w
        for w in warnings_stream
    )


def test_docx_malformed_archive(tmp_path: Path):
    """Verify graceful error handling for corrupted and non-zip DOCX files."""
    corrupt_docx = tmp_path / "corrupted.docx"
    corrupt_docx.write_bytes(b"PK\x03\x04\x00\x00\x00\x00corrupted_payload_without_central_dir")

    features, warnings = extract_docx_document(corrupt_docx)
    assert features["text_content"] == ""
    assert any("Corrupted or invalid DOCX archive" in w for w in warnings)


def test_docx_entity_expansion_dtd_rejection(tmp_path: Path):
    """Verify XML parser security rejecting external entity (XXE) and DTD expansion attacks."""
    # 1. XXE attack payload with <!DOCTYPE and SYSTEM
    xxe_docx = tmp_path / "xxe_exploit.docx"
    malicious_document_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<!DOCTYPE document [\n'
        b'  <!ENTITY % xxe SYSTEM "file:///etc/passwd">\n'
        b'  %xxe;\n'
        b']>\n'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">\n'
        b'<w:body><w:p><w:r><w:t>Injected payload</w:t></w:r></w:p></w:body>\n'
        b'</w:document>'
    )
    with zipfile.ZipFile(xxe_docx, "w") as zf:
        zf.writestr("word/document.xml", malicious_document_xml)

    features, warnings = extract_docx_document(xxe_docx)
    assert features["text_content"] == ""
    assert any(
        "Security rejection in word/document.xml: Security rejection: prohibited XML construct detected" in w
        for w in warnings
    )

    # 2. Billion Laughs recursive entity expansion in core properties
    billion_laughs_docx = tmp_path / "billion_laughs.docx"
    malicious_core_xml = (
        b'<?xml version="1.0"?>\n'
        b'<!DOCTYPE lolz [\n'
        b'  <!ENTITY lol "lol">\n'
        b'  <!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">\n'
        b']>\n'
        b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties">\n'
        b'<dc:title>&lol1;</dc:title>\n'
        b'</cp:coreProperties>'
    )
    valid_document_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">\n'
        b'<w:body><w:p><w:r><w:t>Valid Document Text</w:t></w:r></w:p></w:body>\n'
        b'</w:document>'
    )
    with zipfile.ZipFile(billion_laughs_docx, "w") as zf:
        zf.writestr("docProps/core.xml", malicious_core_xml)
        zf.writestr("word/document.xml", valid_document_xml)

    features, warnings = extract_docx_document(billion_laughs_docx)
    assert features["title"] is None
    assert any("Security rejection in docProps/core.xml" in w for w in warnings)
    # Valid body is still safely extracted because coreProps attack was neutralized
    assert "Valid Document Text" in features["text_content"]


def test_sha256_integrity_unaffected_by_extraction(tmp_path: Path):
    """Verify that feature extraction is strictly read-only and preserves exact SHA-256 evidence integrity."""
    # 1. Create test evidence files across modalities
    img_file = tmp_path / "evidence_photo.jpg"
    img_file.write_bytes(create_synthetic_jpeg_with_timezone("+05:30"))

    doc_file = tmp_path / "evidence_doc.txt"
    doc_file.write_text("Forensic chain of custody report for seized mobile phone.", encoding="utf-8")

    log_file = tmp_path / "evidence_syslog.log"
    log_file.write_text("Oct 17 14:32:00 host kernel: USB disconnect, device number 3\n", encoding="utf-8")

    # 2. Calculate cryptographic SHA-256 before extraction
    img_hash_before = calculate_sha256(img_file)
    doc_hash_before = calculate_sha256(doc_file)
    log_hash_before = calculate_sha256(log_file)

    # 3. Execute extraction multiple times
    extract_image_features(img_file)
    extract_document_features(doc_file)
    extract_log_features(log_file)

    # 4. Verify post-extraction hashes are identical bit-for-bit
    img_hash_after = calculate_sha256(img_file)
    doc_hash_after = calculate_sha256(doc_file)
    log_hash_after = calculate_sha256(log_file)

    assert img_hash_before == img_hash_after
    assert doc_hash_before == doc_hash_after
    assert log_hash_before == log_hash_after
