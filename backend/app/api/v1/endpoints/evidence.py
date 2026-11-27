"""API endpoints for evidence inspection, cryptographic verification, metadata, provenance, and download."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.evidence import Evidence
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.schemas.evidence import EvidenceResponse, EvidenceVerifyResponse
from app.schemas.provenance import ProvenanceResponse
from app.services.hasher import verify_file_hash

router = APIRouter()


def get_evidence_or_404(evidence_id: int, db: Session) -> Evidence:
    """Helper to fetch evidence model or raise 404."""
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence with ID {evidence_id} not found.",
        )
    return evidence


@router.get(
    "/evidence/{evidence_id}",
    response_model=EvidenceResponse,
    summary="Get Evidence Details",
)
def get_evidence(evidence_id: int, db: Session = Depends(get_db)) -> Evidence:
    """Retrieve complete evidence metadata and current processing status."""
    return get_evidence_or_404(evidence_id, db)


@router.get(
    "/evidence/{evidence_id}/verify",
    response_model=EvidenceVerifyResponse,
    summary="Recalculate & Verify Cryptographic Integrity",
)
def verify_evidence_integrity(
    evidence_id: int, db: Session = Depends(get_db)
) -> EvidenceVerifyResponse:
    """Recalculate SHA-256 directly from physical disk and verify against original fingerprint."""
    evidence = get_evidence_or_404(evidence_id, db)

    # Locate physical file
    base_upload = Path(settings.UPLOAD_DIR).resolve()
    file_path = base_upload / f"case_{evidence.case_id}" / evidence.stored_filename

    if not file_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Physical evidence file missing from vault: {evidence.stored_filename}",
        )

    matches, recalculated = verify_file_hash(file_path, evidence.sha256_hash)
    status_str = "verified" if matches else "compromised"

    # Update Provenance status
    provenance = db.query(Provenance).filter(Provenance.evidence_id == evidence.id).first()
    if provenance:
        provenance.integrity_status = status_str
        provenance.transformation_history.append(
            {
                "stage": "verification",
                "action": "sha256_recalculation",
                "recalculated_hash": recalculated,
                "matches": matches,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )

    # Log audit entry
    log_msg = (
        f"Integrity check: recalculated SHA-256 matches registered hash."
        if matches
        else f"ALERT: Hash mismatch! Expected {evidence.sha256_hash}, calculated {recalculated}."
    )
    db.add(
        ProcessingLog(
            evidence_id=evidence.id,
            processing_stage="integrity_verification",
            status="success" if matches else "error",
            message=log_msg,
        )
    )
    db.commit()

    return EvidenceVerifyResponse(
        evidence_id=evidence.id,
        original_filename=evidence.original_filename,
        stored_filename=evidence.stored_filename,
        original_sha256=evidence.sha256_hash,
        recalculated_sha256=recalculated,
        integrity_status=status_str,
        matches=matches,
        verified_at=datetime.now(timezone.utc),
        message="Cryptographic integrity confirmed." if matches else "CRITICAL: Hash mismatch detected!",
    )


@router.get(
    "/evidence/{evidence_id}/metadata",
    response_model=Dict[str, Any],
    summary="Get Extracted Metadata",
)
def get_evidence_metadata(evidence_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Retrieve domain-specific extracted metadata for an evidence asset."""
    evidence = get_evidence_or_404(evidence_id, db)
    return {
        "evidence_id": evidence.id,
        "original_filename": evidence.original_filename,
        "file_type": evidence.file_type,
        "file_size_bytes": evidence.file_size,
        "mime_type": evidence.mime_type,
        "sha256_hash": evidence.sha256_hash,
        "metadata": evidence.extracted_metadata or {},
    }


@router.get(
    "/evidence/{evidence_id}/provenance",
    response_model=ProvenanceResponse,
    summary="Get Provenance Record",
)
def get_evidence_provenance(evidence_id: int, db: Session = Depends(get_db)) -> Provenance:
    """Retrieve complete provenance chain-of-custody data."""
    evidence = get_evidence_or_404(evidence_id, db)
    if not evidence.provenance:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Provenance record not found for this evidence item.",
        )
    return evidence.provenance


@router.get(
    "/evidence/{evidence_id}/download",
    summary="Download Original Evidence File",
)
def download_evidence_file(evidence_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """Download the raw, immutable original evidence file from secure storage."""
    evidence = get_evidence_or_404(evidence_id, db)

    base_upload = Path(settings.UPLOAD_DIR).resolve()
    file_path = base_upload / f"case_{evidence.case_id}" / evidence.stored_filename

    if not file_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Physical evidence file missing from storage vault.",
        )

    return FileResponse(
        path=file_path,
        filename=evidence.original_filename,
        media_type=evidence.mime_type,
    )
