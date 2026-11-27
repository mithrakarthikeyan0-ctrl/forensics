"""Evidence ingestion pipeline coordinator.

Orchestrates validation, atomic file storage, cryptographic hashing,
metadata extraction, database persistence, and provenance logging.
"""

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.services.file_validator import (
    ValidationError,
    generate_stored_filename,
    validate_file_metadata,
)
from app.services.hasher import calculate_sha256
from app.services.metadata_extractor import extract_metadata


def get_case_upload_dir(case_id: int) -> Path:
    """Resolve and ensure creation of case-specific evidence storage directory."""
    base_upload = Path(settings.UPLOAD_DIR).resolve()
    case_dir = base_upload / f"case_{case_id}"
    case_dir.mkdir(parents=True, exist_ok=True)
    return case_dir


def ingest_evidence_file(
    db: Session,
    case_id: int,
    upload_file: UploadFile,
    source_device: Optional[str] = None,
    acquisition_method: str = "manual_upload",
    source_description: Optional[str] = None,
) -> Evidence:
    """Execute end-to-end ingestion pipeline for a single evidence asset.

    Transaction-safe: Cleans up files and rolls back database on any error.
    """
    # 1. Validate that the target Case exists
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise ValidationError(f"Investigation Case ID {case_id} not found.")

    original_filename = upload_file.filename or "unnamed_evidence.bin"

    # 2. Read initial header sample for magic signature validation
    header_sample = upload_file.file.read(8192)
    upload_file.file.seek(0, os.SEEK_END)
    file_size = upload_file.file.tell()
    upload_file.file.seek(0)

    # 3. Validate format, size limits, and binary signatures
    category, mime_type, sanitized_name = validate_file_metadata(
        filename=original_filename,
        header=header_sample,
        file_size=file_size,
        client_mime=upload_file.content_type,
    )

    # 4. Generate safe unique stored filename and target directory
    stored_filename = generate_stored_filename(sanitized_name)
    case_dir = get_case_upload_dir(case_id)
    dest_path = case_dir / stored_filename

    temp_stored = False
    try:
        # 5. Store raw immutable file on disk in 64KB streaming chunks
        with open(dest_path, "wb") as out_file:
            shutil.copyfileobj(upload_file.file, out_file)
        temp_stored = True

        # 6. Calculate cryptographic SHA-256 fingerprint
        sha256_hash = calculate_sha256(dest_path)

        # 7. Extract domain-specific metadata
        extracted_meta = extract_metadata(dest_path, category)

        # 8. Create Evidence record
        evidence = Evidence(
            case_id=case_id,
            original_filename=sanitized_name,
            stored_filename=stored_filename,
            file_type=category,
            file_size=file_size,
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            source_device=source_device,
            original_timestamp=None,
            extracted_metadata=extracted_meta,
            processing_status="completed",
        )
        db.add(evidence)
        db.flush()  # Flush to acquire evidence.id

        # 9. Create Provenance chain-of-custody record
        provenance = Provenance(
            evidence_id=evidence.id,
            acquisition_method=acquisition_method,
            acquisition_timestamp=datetime.now(timezone.utc),
            source_description=source_description,
            transformation_history=[
                {
                    "stage": "ingestion",
                    "action": "raw_capture_and_hashing",
                    "sha256": sha256_hash,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ],
            integrity_status="verified",
        )
        db.add(provenance)

        # 10. Create audit logs
        audit_stages = [
            ("file_validation", "success", f"Validated signature for {category} format."),
            ("storage", "success", f"Stored file as {stored_filename} in case vault."),
            ("cryptographic_hash", "success", f"Calculated SHA-256 fingerprint: {sha256_hash}"),
            ("metadata_extraction", "success", f"Extracted {len(extracted_meta)} metadata attributes."),
            ("provenance_registration", "success", "Registered initial chain-of-custody record."),
        ]
        for stage, status, msg in audit_stages:
            db.add(
                ProcessingLog(
                    evidence_id=evidence.id,
                    processing_stage=stage,
                    status=status,
                    message=msg,
                )
            )

        db.commit()
        db.refresh(evidence)
        return evidence

    except Exception as e:
        db.rollback()
        # Clean up stored physical file so no orphaned files remain on disk
        if temp_stored and dest_path.exists():
            try:
                dest_path.unlink()
            except Exception:
                pass
        raise e
