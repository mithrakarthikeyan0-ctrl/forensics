"""API endpoints for evidence inspection, cryptographic verification, metadata, provenance, and download."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.schemas.evidence import EvidenceResponse, EvidenceVerifyResponse
from app.schemas.extracted_feature import (
    ExtractedFeatureResponse,
    ExtractionStatusResponse,
    ExtractionTriggerRequest,
)
from app.schemas.provenance import ProvenanceResponse
from app.schemas.embedding import (
    EmbeddingGenerateRequest,
    EmbeddingGenerateResponse,
    EmbeddingStatusResponse,
    EmbeddingItemResponse,
    EmbeddingSearchRequest,
    EmbeddingSearchResponse,
)
from app.services.feature_extraction import (
    get_extracted_features,
    run_feature_extraction,
)
from app.services.embedding_pipeline import (
    generate_evidence_embeddings,
    get_evidence_embeddings_status,
    get_evidence_embeddings_list,
    search_evidence_embeddings,
)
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


@router.post(
    "/evidence/embeddings/search",
    response_model=EmbeddingSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Semantic Vector Similarity Search Across Evidence Chunks",
)
def search_embeddings(
    payload: EmbeddingSearchRequest,
    db: Session = Depends(get_db),
) -> EmbeddingSearchResponse:
    """Search ingested evidence chunks using cosine similarity in semantic embedding space.

    Strictly scoped to an existing investigation case (`case_id`).
    """
    case = db.query(Case).filter(Case.id == payload.case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {payload.case_id} not found.",
        )

    try:
        results = search_evidence_embeddings(
            db=db,
            query=payload.query,
            case_id=payload.case_id,
            evidence_id=payload.evidence_id,
            top_k=payload.top_k,
            min_score=payload.min_score,
            model_name=payload.model_name,
        )
        return EmbeddingSearchResponse(**results)
    except LookupError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Embedding search error: {str(e)}",
        )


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


@router.post(
    "/evidence/{evidence_id}/extract",
    response_model=ExtractedFeatureResponse,
    status_code=status.HTTP_200_OK,
    summary="Trigger Multimodal Feature Extraction",
)
def trigger_feature_extraction(
    evidence_id: int,
    payload: ExtractionTriggerRequest = ExtractionTriggerRequest(),
    db: Session = Depends(get_db),
) -> ExtractedFeature:
    """Trigger or re-run multimodal feature extraction for an evidence asset."""
    return run_feature_extraction(evidence_id, db, reextract=payload.reextract)


@router.get(
    "/evidence/{evidence_id}/features",
    response_model=ExtractedFeatureResponse,
    summary="Get Extracted Multimodal Features",
)
def get_features(
    evidence_id: int, db: Session = Depends(get_db)
) -> ExtractedFeature:
    """Retrieve structured extracted features (dimensions, EXIF, text, chunks, log events)."""
    return get_extracted_features(evidence_id, db)


@router.get(
    "/evidence/{evidence_id}/features/status",
    response_model=ExtractionStatusResponse,
    summary="Get Feature Extraction Status & Errors",
)
def get_features_status(
    evidence_id: int, db: Session = Depends(get_db)
) -> ExtractionStatusResponse:
    """Retrieve processing status, error list, and timestamps for feature extraction."""
    evidence = get_evidence_or_404(evidence_id, db)
    feature_record = (
        db.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence_id)
        .first()
    )

    if not feature_record:
        return ExtractionStatusResponse(
            evidence_id=evidence.id,
            modality=evidence.file_type.lower(),
            extraction_status="pending",
            extraction_timestamp=None,
            errors=[],
            extractor_service=None,
        )

    return ExtractionStatusResponse(
        evidence_id=evidence.id,
        modality=feature_record.modality,
        extraction_status=feature_record.extraction_status,
        extraction_timestamp=feature_record.extraction_timestamp,
        errors=feature_record.errors or [],
        extractor_service=feature_record.extractor_service,
    )


# =============================================================================
# Milestone 2B: Text Semantic Embedding Endpoints
# =============================================================================

@router.post(
    "/evidence/{evidence_id}/embeddings/generate",
    response_model=EmbeddingGenerateResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Semantic Embeddings for Evidence Chunks",
)
def generate_embeddings_endpoint(
    evidence_id: int,
    payload: EmbeddingGenerateRequest = EmbeddingGenerateRequest(),
    db: Session = Depends(get_db),
) -> EmbeddingGenerateResponse:
    """Generate 384-dimensional dense semantic vectors using sentence-transformers/all-MiniLM-L6-v2."""
    get_evidence_or_404(evidence_id, db)
    try:
        result = generate_evidence_embeddings(
            db=db,
            evidence_id=evidence_id,
            reprocess=payload.reprocess,
            model_name=payload.model_name,
        )
        return EmbeddingGenerateResponse(**result)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Embedding model execution error: {str(e)}",
        )


@router.get(
    "/evidence/{evidence_id}/embeddings/status",
    response_model=EmbeddingStatusResponse,
    summary="Get Evidence Embedding Generation Status",
)
def get_embeddings_status_endpoint(
    evidence_id: int,
    model_name: Optional[str] = None,
    db: Session = Depends(get_db),
) -> EmbeddingStatusResponse:
    """Retrieve status, count, and model metadata for an evidence item's embeddings."""
    get_evidence_or_404(evidence_id, db)
    status_data = get_evidence_embeddings_status(
        db=db, evidence_id=evidence_id, model_name=model_name
    )
    return EmbeddingStatusResponse(**status_data)


@router.get(
    "/evidence/{evidence_id}/embeddings",
    response_model=List[EmbeddingItemResponse],
    summary="List Granular Embeddings for Evidence Item",
)
def get_embeddings_endpoint(
    evidence_id: int,
    model_name: Optional[str] = None,
    db: Session = Depends(get_db),
) -> List[EmbeddingItemResponse]:
    """Retrieve list of embedded chunks for an evidence item."""
    get_evidence_or_404(evidence_id, db)
    records = get_evidence_embeddings_list(
        db=db, evidence_id=evidence_id, model_name=model_name
    )
    return [EmbeddingItemResponse.model_validate(r) for r in records]
