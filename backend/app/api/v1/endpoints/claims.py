"""Case-isolated REST API endpoints for deterministic and manual EvidenceClaim management."""

from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.case import Case
from app.models.conflict import ClaimExtractionObservation, EvidenceClaim
from app.models.evidence import Evidence
from app.schemas.conflict import (
    ClaimExtractRequest,
    ClaimExtractResponse,
    ClaimExtractionObservationResponse,
    ClaimListResponse,
    ClaimVerificationUpdate,
    EvidenceClaimResponse,
    ManualClaimCreate,
)
from app.services.claim_extractor import create_manual_claim, extract_case_claims, verify_claim
from app.services.temporal.timezone_normalizer import as_utc

router = APIRouter()


def _get_case_or_404(case_id: int, db: Session) -> Case:
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {case_id} not found.",
        )
    return case


def _serialize_claim(
    claim: EvidenceClaim,
    filename: Optional[str],
    observations: Optional[List[ClaimExtractionObservation]] = None,
) -> EvidenceClaimResponse:
    obs_list = observations if observations is not None else list(claim.extraction_observations or [])
    return EvidenceClaimResponse(
        id=claim.id,
        case_id=claim.case_id,
        evidence_id=claim.evidence_id,
        original_filename=filename,
        temporal_observation_id=claim.temporal_observation_id,
        claim_origin=claim.claim_origin,  # type: ignore[arg-type]
        modality=claim.modality,  # type: ignore[arg-type]
        claim_type=claim.claim_type,  # type: ignore[arg-type]
        claim_text=claim.claim_text,
        subject=claim.subject,
        predicate=claim.predicate,
        object_value=claim.object_value,
        polarity=claim.polarity,  # type: ignore[arg-type]
        event_reference=claim.event_reference,
        entities_json=claim.entities_json or [],
        temporal_start_utc=as_utc(claim.temporal_start_utc),
        temporal_end_utc=as_utc(claim.temporal_end_utc),
        temporal_uncertainty_seconds=claim.temporal_uncertainty_seconds,
        source_field=claim.source_field,
        source_location_key=claim.source_location_key,
        source_location=claim.source_location or {},
        extraction_method=claim.extraction_method,
        extractor_version=claim.extractor_version,
        extraction_confidence=claim.extraction_confidence,
        analyst_assessed_reliability=claim.analyst_assessed_reliability,
        confidence_score=claim.confidence_score,
        verification_status=claim.verification_status,  # type: ignore[arg-type]
        investigator_attribution=claim.investigator_attribution,
        attribution_authenticated=False,
        is_superseded=bool(claim.is_superseded),
        superseded_by_claim_id=claim.superseded_by_claim_id,
        extraction_observations=[
            ClaimExtractionObservationResponse(
                id=obs.id,
                extractor_version=obs.extractor_version,
                extraction_method=obs.extraction_method,
                extraction_confidence=obs.extraction_confidence,
                source_field=obs.source_field,
                source_location=obs.source_location or {},
                observed_at=as_utc(obs.observed_at) or obs.observed_at,
            )
            for obs in obs_list
        ],
        created_at=as_utc(claim.created_at) or claim.created_at,
        updated_at=as_utc(claim.updated_at) or claim.updated_at,
    )


@router.post(
    "/cases/{case_id}/claims/extract",
    response_model=ClaimExtractResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract Deterministic Claims for Case Evidence",
)
def extract_case_claims_endpoint(
    case_id: int,
    payload: Optional[ClaimExtractRequest] = None,
    db: Session = Depends(get_db),
) -> ClaimExtractResponse:
    """Idempotently extract deterministic machine claims from structured case evidence."""
    _get_case_or_404(case_id, db)
    eff_payload = payload or ClaimExtractRequest()
    try:
        res = extract_case_claims(
            db=db,
            case_id=case_id,
            evidence_ids=eff_payload.evidence_ids,
        )
        return ClaimExtractResponse(**res)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post(
    "/cases/{case_id}/claims",
    response_model=EvidenceClaimResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Investigator-Entered Evidence Claim",
)
def create_manual_claim_endpoint(
    case_id: int,
    payload: ManualClaimCreate,
    db: Session = Depends(get_db),
) -> EvidenceClaimResponse:
    """Persist a manual investigator claim tied strictly to an evidence item in the case."""
    _get_case_or_404(case_id, db)
    try:
        claim = create_manual_claim(
            db=db,
            case_id=case_id,
            evidence_id=payload.evidence_id,
            claim_text=payload.claim_text,
            modality=payload.modality,
            claim_type=payload.claim_type,
            investigator_attribution=payload.investigator_attribution,
            subject=payload.subject,
            predicate=payload.predicate,
            object_value=payload.object_value,
            polarity=payload.polarity,
            event_reference=payload.event_reference,
            entities_json=payload.entities_json,
            temporal_observation_id=payload.temporal_observation_id,
            temporal_start_utc=payload.temporal_start_utc,
            temporal_end_utc=payload.temporal_end_utc,
            temporal_uncertainty_seconds=payload.temporal_uncertainty_seconds,
            source_field=payload.source_field,
            source_location=payload.source_location,
            analyst_assessed_reliability=payload.analyst_assessed_reliability,
        )
        ev = db.query(Evidence).filter(Evidence.id == claim.evidence_id).first()
        return _serialize_claim(claim, ev.original_filename if ev else None, observations=[])
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/claims",
    response_model=ClaimListResponse,
    summary="List Evidence Claims for Case (Paginated)",
)
def list_case_claims_endpoint(
    case_id: int,
    evidence_id: Optional[int] = None,
    claim_origin: Optional[str] = None,
    modality: Optional[str] = None,
    claim_type: Optional[str] = None,
    verification_status: Optional[str] = None,
    include_superseded: bool = False,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> ClaimListResponse:
    """List machine and manual claims scoped strictly to case_id with pagination."""
    _get_case_or_404(case_id, db)

    if skip < 0 or limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pagination parameters must satisfy skip >= 0 and 1 <= limit <= 200.",
        )

    if evidence_id is not None:
        ev_check = (
            db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.case_id == case_id)
            .first()
        )
        if not ev_check:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Evidence ID {evidence_id} not found in Case ID {case_id}.",
            )

    q = (
        db.query(EvidenceClaim, Evidence.original_filename)
        .join(Evidence, EvidenceClaim.evidence_id == Evidence.id)
        .filter(
            EvidenceClaim.case_id == case_id,
            Evidence.case_id == case_id,
        )
    )

    if not include_superseded:
        q = q.filter(EvidenceClaim.is_superseded.is_(False))
    if evidence_id is not None:
        q = q.filter(EvidenceClaim.evidence_id == evidence_id)
    if claim_origin:
        q = q.filter(EvidenceClaim.claim_origin == claim_origin)
    if modality:
        q = q.filter(EvidenceClaim.modality == modality)
    if claim_type:
        q = q.filter(EvidenceClaim.claim_type == claim_type)
    if verification_status:
        q = q.filter(EvidenceClaim.verification_status == verification_status)

    total = q.count()
    rows = q.order_by(EvidenceClaim.id.asc()).offset(skip).limit(limit).all()

    claim_ids = [claim.id for claim, _ in rows]
    obs_by_claim: Dict[int, List[ClaimExtractionObservation]] = {}
    if claim_ids:
        obs_rows = (
            db.query(ClaimExtractionObservation)
            .filter(
                ClaimExtractionObservation.case_id == case_id,
                ClaimExtractionObservation.claim_id.in_(claim_ids),
            )
            .order_by(ClaimExtractionObservation.observed_at.asc(), ClaimExtractionObservation.id.asc())
            .all()
        )
        for o in obs_rows:
            obs_by_claim.setdefault(o.claim_id, []).append(o)

    items = [
        _serialize_claim(claim, fname, observations=obs_by_claim.get(claim.id, []))
        for claim, fname in rows
    ]

    return ClaimListResponse(
        case_id=case_id,
        total=total,
        skip=skip,
        limit=limit,
        items=items,
    )


@router.patch(
    "/cases/{case_id}/claims/{claim_id}/verification",
    response_model=EvidenceClaimResponse,
    summary="Explicitly Verify or Update Claim Verification Status",
)
def verify_case_claim_endpoint(
    case_id: int,
    claim_id: int,
    payload: ClaimVerificationUpdate,
    db: Session = Depends(get_db),
) -> EvidenceClaimResponse:
    """Explicit analyst verification endpoint; the only action allowed to assign VERIFIED_BY_ANALYST."""
    _get_case_or_404(case_id, db)
    try:
        claim = verify_claim(
            db=db,
            case_id=case_id,
            claim_id=claim_id,
            verification_status=payload.verification_status,
            reviewer_attribution=payload.reviewer_attribution,
            verification_notes=payload.verification_notes,
            analyst_assessed_reliability=payload.analyst_assessed_reliability,
        )
        ev = db.query(Evidence).filter(Evidence.id == claim.evidence_id).first()
        return _serialize_claim(claim, ev.original_filename if ev else None)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/claims/{claim_id}",
    response_model=EvidenceClaimResponse,
    summary="Get Specific Evidence Claim in Case",
)
def get_case_claim_endpoint(
    case_id: int,
    claim_id: int,
    db: Session = Depends(get_db),
) -> EvidenceClaimResponse:
    """Retrieve a single EvidenceClaim verified to belong to the requested case."""
    _get_case_or_404(case_id, db)

    row = (
        db.query(EvidenceClaim, Evidence.original_filename)
        .join(Evidence, EvidenceClaim.evidence_id == Evidence.id)
        .filter(
            EvidenceClaim.id == claim_id,
            EvidenceClaim.case_id == case_id,
            Evidence.case_id == case_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Claim ID {claim_id} not found in Case ID {case_id}.",
        )
    claim, fname = row
    return _serialize_claim(claim, fname)
