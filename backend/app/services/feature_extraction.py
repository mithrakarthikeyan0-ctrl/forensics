"""Feature extraction coordinator service for digital forensic assets.

Orchestrates multimodal feature extraction, audit logging in ProcessingLog,
and idempotent database persistence into ExtractedFeature.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.services.extractors.image_extractor import extract_image_features
from app.services.extractors.document_extractor import extract_document_features
from app.services.extractors.log_extractor import extract_log_features


EXTRACTOR_VERSION = "milestone_2a_extractor_v1"


def utc_now():
    return datetime.now(timezone.utc)


def get_evidence_file_path(evidence: Evidence) -> Path:
    """Resolve absolute filesystem path for an evidence record."""
    # Settings upload dir is relative to backend root
    base_upload = Path(settings.UPLOAD_DIR).resolve()
    return base_upload / f"case_{evidence.case_id}" / evidence.stored_filename


def run_feature_extraction(
    evidence_id: int,
    db: Session,
    reextract: bool = False,
) -> ExtractedFeature:
    """Execute feature extraction on an evidence item and persist results.

    Args:
        evidence_id: Primary key of Evidence.
        db: SQLAlchemy database session.
        reextract: If True, recalculates features even if already present.

    Returns:
        Persisted ExtractedFeature entity.
    """
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence with ID {evidence_id} not found.",
        )

    # 1. Idempotency check: Return existing features if already completed and reextract is False
    existing_feature = (
        db.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence_id)
        .first()
    )
    if existing_feature and not reextract:
        return existing_feature

    # 2. Verify file presence on disk
    file_path = get_evidence_file_path(evidence)
    if not file_path.exists():
        error_msg = f"Evidence binary not found on disk at {file_path}"
        feature_record = existing_feature or ExtractedFeature(
            evidence_id=evidence.id,
            modality=evidence.file_type.lower(),
            extracted_features={},
            extraction_status="failed",
            extraction_timestamp=utc_now(),
            errors=[error_msg],
            extractor_service=EXTRACTOR_VERSION,
        )
        if not existing_feature:
            db.add(feature_record)
        else:
            feature_record.extraction_status = "failed"
            feature_record.errors = [error_msg]
            feature_record.extraction_timestamp = utc_now()

        # Audit log failure
        audit_log = ProcessingLog(
            evidence_id=evidence.id,
            processing_stage="feature_extraction",
            status="error",
            message=error_msg,
            timestamp=utc_now(),
        )
        db.add(audit_log)
        db.commit()
        db.refresh(feature_record)
        return feature_record

    # 3. Route to specialized modality extractor
    file_category = evidence.file_type.upper()
    extracted_data: Dict[str, Any] = {}
    warnings: List[str] = []
    modality = file_category.lower()

    if file_category == "IMAGE":
        modality = "image"
        extracted_data, warnings = extract_image_features(file_path)

    elif file_category == "DOCUMENT":
        modality = "document"
        extracted_data, warnings = extract_document_features(file_path)

    elif file_category == "LOG":
        modality = "log"
        extracted_data, warnings = extract_log_features(file_path)

    else:
        # Fallback for other modalities (e.g., video, audio) in future milestones
        modality = file_category.lower()
        warnings.append(
            f"Dedicated feature extractor for modality '{file_category}' is scheduled for later milestone."
        )
        extracted_data = {
            "format": file_path.suffix.lstrip(".").upper(),
            "file_size_bytes": file_path.stat().st_size if file_path.exists() else 0,
            "raw_metadata": evidence.extracted_metadata or {},
        }

    # 4. Determine extraction status
    if not extracted_data and warnings:
        extraction_status = "failed"
    elif warnings:
        extraction_status = "partial"
    else:
        extraction_status = "completed"

    # 5. Persist or update ExtractedFeature record (upsert)
    if existing_feature:
        existing_feature.modality = modality
        existing_feature.extracted_features = extracted_data
        existing_feature.extraction_status = extraction_status
        existing_feature.extraction_timestamp = utc_now()
        existing_feature.errors = warnings
        existing_feature.extractor_service = EXTRACTOR_VERSION
        target_record = existing_feature
    else:
        target_record = ExtractedFeature(
            evidence_id=evidence.id,
            modality=modality,
            extracted_features=extracted_data,
            extraction_status=extraction_status,
            extraction_timestamp=utc_now(),
            errors=warnings,
            extractor_service=EXTRACTOR_VERSION,
        )
        db.add(target_record)

    # 6. Record audit trail in ProcessingLog
    audit_status = (
        "success" if extraction_status == "completed"
        else "warning" if extraction_status == "partial"
        else "error"
    )
    log_message = (
        f"Completed feature extraction for {modality} evidence "
        f"('{evidence.original_filename}'). Status: {extraction_status}. "
        f"Warnings/Errors: {len(warnings)}."
    )
    audit_log = ProcessingLog(
        evidence_id=evidence.id,
        processing_stage="feature_extraction",
        status=audit_status,
        message=log_message,
        timestamp=utc_now(),
    )
    db.add(audit_log)

    # 7. Commit transaction
    db.commit()
    db.refresh(target_record)
    return target_record


def get_extracted_features(evidence_id: int, db: Session) -> ExtractedFeature:
    """Retrieve existing extracted features for an evidence item."""
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence with ID {evidence_id} not found.",
        )

    feature_record = (
        db.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence_id)
        .first()
    )
    if not feature_record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No extracted features found for Evidence {evidence_id}. Call POST /api/evidence/{evidence_id}/extract first.",
        )

    return feature_record
