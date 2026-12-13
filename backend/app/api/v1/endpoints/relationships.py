"""Case-isolated REST API endpoints for relationship candidate screening (Milestone 2E.2.1)."""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.case import Case
from app.models.conflict import (
    EvidenceRelationship,
    RelationshipCandidate,
    RelationshipVerification,
)
from app.schemas.conflict import (
    EvidenceRelationshipResponse,
    RelationshipCandidateGenerateRequest,
    RelationshipCandidateGenerateResponse,
    RelationshipCandidateListResponse,
    RelationshipCandidateResponse,
    RelationshipVerificationListResponse,
    RelationshipVerificationResponse,
    RelationshipVerifyRequest,
    RelationshipVerifyRunResponse,
    VerifiedRelationshipDetailResponse,
)
from app.services.embedding_service import DEFAULT_MODEL_NAME, DEFAULT_MODEL_REVISION
from app.services.image_embedding_service import (
    DEFAULT_CLIP_MODEL_NAME,
    DEFAULT_CLIP_MODEL_REVISION,
)
from app.services.relationship_candidate_service import (
    CandidateGenerationConfig,
    generate_relationship_candidates,
    list_relationship_candidates,
)
from app.services.relationship_verification_service import (
    VerificationConfig,
    get_case_relationship_detail,
    list_relationship_verifications,
    verify_case_relationships,
)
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


def _serialize_candidate(cand: RelationshipCandidate) -> RelationshipCandidateResponse:
    is_swapped = cand.source_claim_id == cand.canonical_claim_b_id
    src_ev_id = cand.evidence_b_id if is_swapped else cand.evidence_a_id
    tgt_ev_id = cand.evidence_a_id if is_swapped else cand.evidence_b_id
    return RelationshipCandidateResponse(
        id=cand.id,
        case_id=cand.case_id,
        source_claim_id=cand.source_claim_id,
        target_claim_id=cand.target_claim_id,
        canonical_claim_a_id=cand.canonical_claim_a_id,
        canonical_claim_b_id=cand.canonical_claim_b_id,
        source_evidence_id=src_ev_id,
        target_evidence_id=tgt_ev_id,
        evidence_a_id=cand.evidence_a_id,
        evidence_b_id=cand.evidence_b_id,
        candidate_category=cand.candidate_category,  # type: ignore[arg-type]
        candidate_status=cand.candidate_status,  # type: ignore[arg-type]
        retrieval_signals=cand.retrieval_signals or [],
        similarity_scores=cand.similarity_scores or {},
        temporal_compatibility=cand.temporal_compatibility or {},
        priority_score=cand.priority_score,
        generation_method=cand.generation_method,
        generator_version=cand.generator_version,
        generated_at=as_utc(cand.generated_at) or cand.generated_at,
        updated_at=as_utc(cand.updated_at) or cand.updated_at,
        selection_explanation=cand.selection_explanation,
        limitations_and_gaps=cand.limitations_and_gaps or [],
    )


@router.post(
    "/cases/{case_id}/relationships/candidates/generate",
    response_model=RelationshipCandidateGenerateResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Case-Isolated Relationship Candidates",
)
def generate_relationship_candidates_endpoint(
    case_id: int,
    payload: Optional[RelationshipCandidateGenerateRequest] = None,
    db: Session = Depends(get_db),
) -> RelationshipCandidateGenerateResponse:
    """Deterministically screen claim pairs in one case for downstream relationship review."""
    _get_case_or_404(case_id, db)
    req = payload or RelationshipCandidateGenerateRequest()
    cfg = CandidateGenerationConfig(
        include_superseded=req.include_superseded,
        include_same_evidence=req.include_same_evidence,
        include_shared_entity=req.include_shared_entity,
        include_text_similarity=req.include_text_similarity,
        include_visual_similarity=req.include_visual_similarity,
        include_temporal_proximity=req.include_temporal_proximity,
        text_similarity_threshold=req.text_similarity_threshold,
        visual_similarity_threshold=req.visual_similarity_threshold,
        temporal_window_seconds=req.temporal_window_seconds,
        text_model_name=req.text_model_name or DEFAULT_MODEL_NAME,
        text_model_version=req.text_model_version or DEFAULT_MODEL_REVISION,
        visual_model_name=req.visual_model_name or DEFAULT_CLIP_MODEL_NAME,
        visual_model_version=req.visual_model_version or DEFAULT_CLIP_MODEL_REVISION,
        top_k_per_signal=req.top_k_per_signal,
        max_candidates=req.max_candidates,
    )
    try:
        res = generate_relationship_candidates(db=db, case_id=case_id, config=cfg)
        return RelationshipCandidateGenerateResponse(
            case_id=res["case_id"],
            evaluated_claims_count=res["evaluated_claims_count"],
            superseded_claims_skipped=res["superseded_claims_skipped"],
            superseded_candidates_marked=res["superseded_candidates_marked"],
            newly_created_candidates=res["newly_created_candidates"],
            updated_existing_candidates=res["updated_existing_candidates"],
            preserved_existing_candidates=res["preserved_existing_candidates"],
            total_selected_candidates=res["total_selected_candidates"],
            generation_method=res["generation_method"],
            generator_version=res["generator_version"],
            telemetry=res["telemetry"],
            limitations=res["limitations"],
            candidates=[_serialize_candidate(c) for c in res["candidates"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/relationships/candidates",
    response_model=RelationshipCandidateListResponse,
    summary="List Screened Relationship Candidates for Case (Paginated)",
)
def list_relationship_candidates_endpoint(
    case_id: int,
    candidate_category: Optional[str] = None,
    candidate_status: Optional[str] = None,
    claim_id: Optional[int] = None,
    evidence_id: Optional[int] = None,
    include_superseded_pairs: bool = False,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> RelationshipCandidateListResponse:
    """List screened RelationshipCandidate rows scoped strictly to case_id."""
    _get_case_or_404(case_id, db)

    if skip < 0 or limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pagination parameters must satisfy skip >= 0 and 1 <= limit <= 200.",
        )

    try:
        res = list_relationship_candidates(
            db=db,
            case_id=case_id,
            candidate_category=candidate_category,
            candidate_status=candidate_status,
            claim_id=claim_id,
            evidence_id=evidence_id,
            include_superseded_pairs=include_superseded_pairs,
            skip=skip,
            limit=limit,
        )
        return RelationshipCandidateListResponse(
            case_id=res["case_id"],
            total=res["total"],
            skip=res["skip"],
            limit=res["limit"],
            items=[_serialize_candidate(c) for c in res["items"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


def _serialize_verification(ver: RelationshipVerification) -> RelationshipVerificationResponse:
    is_swapped = ver.source_claim_id == ver.canonical_claim_b_id
    src_ev_id = ver.evidence_b_id if is_swapped else ver.evidence_a_id
    tgt_ev_id = ver.evidence_a_id if is_swapped else ver.evidence_b_id
    return RelationshipVerificationResponse(
        id=ver.id,
        case_id=ver.case_id,
        candidate_id=ver.candidate_id,
        relationship_id=ver.relationship_id,
        source_claim_id=ver.source_claim_id,
        target_claim_id=ver.target_claim_id,
        canonical_claim_a_id=ver.canonical_claim_a_id,
        canonical_claim_b_id=ver.canonical_claim_b_id,
        source_evidence_id=src_ev_id,
        target_evidence_id=tgt_ev_id,
        evidence_a_id=ver.evidence_a_id,
        evidence_b_id=ver.evidence_b_id,
        decision_status=ver.decision_status,  # type: ignore[arg-type]
        relationship_type=ver.relationship_type,  # type: ignore[arg-type]
        proposed_relationship_type=ver.proposed_relationship_type,  # type: ignore[arg-type]
        verification_signals=ver.verification_signals or {},
        supporting_observations=ver.supporting_observations or [],
        contradictory_observations=ver.contradictory_observations or [],
        missing_information=ver.missing_information or [],
        decision_rationale=ver.decision_rationale,
        uncertainty_and_limitations=ver.uncertainty_and_limitations,
        verification_method=ver.verification_method,
        verification_version=ver.verification_version,
        is_current=bool(ver.is_current),
        superseded_by_verification_id=ver.superseded_by_verification_id,
        analyst_decision_preserved=bool(ver.analyst_decision_preserved),
        decided_at=as_utc(ver.decided_at) or ver.decided_at,
    )


def _serialize_relationship(rel: EvidenceRelationship) -> EvidenceRelationshipResponse:
    return EvidenceRelationshipResponse(
        id=rel.id,
        case_id=rel.case_id,
        source_claim_id=rel.source_claim_id,
        target_claim_id=rel.target_claim_id,
        canonical_claim_a_id=rel.canonical_claim_a_id,
        canonical_claim_b_id=rel.canonical_claim_b_id,
        evidence_a_id=rel.evidence_a_id,
        evidence_b_id=rel.evidence_b_id,
        relationship_type=rel.relationship_type,  # type: ignore[arg-type]
        link_status=rel.link_status,  # type: ignore[arg-type]
        matching_rationale=rel.matching_rationale,
        supporting_signals=rel.supporting_signals or {},
        relationship_confidence=rel.relationship_confidence,
        review_status=rel.review_status,  # type: ignore[arg-type]
        created_at=as_utc(rel.created_at) or rel.created_at,
    )


@router.post(
    "/cases/{case_id}/relationships/verify",
    response_model=RelationshipVerifyRunResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify Case-Isolated Relationship Candidates",
)
def verify_case_relationships_endpoint(
    case_id: int,
    payload: Optional[RelationshipVerifyRequest] = None,
    db: Session = Depends(get_db),
) -> RelationshipVerifyRunResponse:
    """Evaluate relationship candidates independently using deterministic forensic rules."""
    _get_case_or_404(case_id, db)
    req = payload or RelationshipVerifyRequest()
    cfg = VerificationConfig(
        proposed_relationship_type=req.proposed_relationship_type,
        same_event_temporal_tolerance_seconds=req.same_event_temporal_tolerance_seconds,
        causal_max_gap_seconds=req.causal_max_gap_seconds,
        include_superseded=req.include_superseded,
    )
    try:
        res = verify_case_relationships(
            db=db,
            case_id=case_id,
            candidate_ids=req.candidate_ids,
            config=cfg,
        )
        return RelationshipVerifyRunResponse(
            case_id=res["case_id"],
            evaluated_candidates_count=res["evaluated_candidates_count"],
            verified_count=res["verified_count"],
            rejected_count=res["rejected_count"],
            requires_review_count=res["requires_review_count"],
            insufficient_information_count=res["insufficient_information_count"],
            preserved_existing_decisions=res["preserved_existing_decisions"],
            preserved_analyst_decisions=res["preserved_analyst_decisions"],
            newly_created_relationships=res["newly_created_relationships"],
            verification_method=res["verification_method"],
            verification_version=res["verification_version"],
            verifications=[_serialize_verification(v) for v in res["verifications"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/relationships/verification",
    response_model=RelationshipVerificationListResponse,
    summary="List Relationship Verification Decisions for Case (Paginated)",
)
def list_relationship_verifications_endpoint(
    case_id: int,
    decision_status: Optional[str] = None,
    relationship_type: Optional[str] = None,
    include_history: bool = False,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> RelationshipVerificationListResponse:
    """List relationship verification records strictly scoped to case_id."""
    _get_case_or_404(case_id, db)
    if skip < 0 or limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pagination parameters must satisfy skip >= 0 and 1 <= limit <= 200.",
        )
    try:
        res = list_relationship_verifications(
            db=db,
            case_id=case_id,
            decision_status=decision_status,
            relationship_type=relationship_type,
            include_history=include_history,
            skip=skip,
            limit=limit,
        )
        return RelationshipVerificationListResponse(
            case_id=res["case_id"],
            total=res["total"],
            skip=res["skip"],
            limit=res["limit"],
            items=[_serialize_verification(v) for v in res["items"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/relationships/{relationship_id}",
    response_model=VerifiedRelationshipDetailResponse,
    summary="Get Verified Evidence Relationship in Case",
)
def get_case_relationship_detail_endpoint(
    case_id: int,
    relationship_id: int,
    db: Session = Depends(get_db),
) -> VerifiedRelationshipDetailResponse:
    """Retrieve a single verified EvidenceRelationship and its current verification provenance."""
    _get_case_or_404(case_id, db)
    try:
        rel, ver = get_case_relationship_detail(
            db=db,
            case_id=case_id,
            relationship_id=relationship_id,
        )
        return VerifiedRelationshipDetailResponse(
            relationship=_serialize_relationship(rel),
            current_verification=_serialize_verification(ver) if ver else None,
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
