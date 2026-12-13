"""Case-isolated REST API endpoints for deterministic conflict detection (Milestone 2E.2.3)."""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.v1.endpoints.relationships import _get_case_or_404, _serialize_relationship
from app.core.database import get_db
from app.models.conflict import ConflictAssessment
from app.schemas.conflict import (
    CaseWorkflowSummaryResponse,
    ConflictAnalyzeRequest,
    ConflictAnalyzeResponse,
    ConflictAssessmentResponse,
    ConflictDetailResponse,
    ConflictListResponse,
    ConflictOverviewSummary,
    ConflictReviewRequest,
    ConflictReviewResponse,
)
from app.services.conflict_detection_service import (
    ConflictDetectionConfig,
    analyze_case_conflicts,
    get_case_conflict_enriched_detail,
    get_case_workflow_summary,
    list_case_conflicts,
    review_case_conflict,
)
from app.services.temporal.timezone_normalizer import as_utc

router = APIRouter()


def _serialize_conflict(assessment: ConflictAssessment) -> ConflictAssessmentResponse:
    return ConflictAssessmentResponse(
        id=assessment.id,
        case_id=assessment.case_id,
        relationship_id=assessment.relationship_id,
        conflict_category=assessment.conflict_category,  # type: ignore[arg-type]
        is_conflict=bool(assessment.is_conflict),
        severity=assessment.severity,  # type: ignore[arg-type]
        involved_evidence_ids=list(assessment.involved_evidence_ids or []),
        involved_claim_ids=list(assessment.involved_claim_ids or []),
        detection_method=assessment.detection_method,
        model_or_rule_version=assessment.model_or_rule_version,
        supporting_observations=list(assessment.supporting_observations or []),
        contradicting_observations=list(assessment.contradicting_observations or []),
        decision_state=assessment.decision_state,  # type: ignore[arg-type]
        suppression_reasons=list(assessment.suppression_reasons or []),
        observed_values=dict(assessment.observed_values or {}),
        expected_conditions=dict(assessment.expected_conditions or {}),
        supporting_claim_ids=list(assessment.supporting_claim_ids or []),
        contradicting_claim_ids=list(assessment.contradicting_claim_ids or []),
        human_review_required=bool(assessment.human_review_required),
        is_current=bool(assessment.is_current),
        superseded_by_assessment_id=assessment.superseded_by_assessment_id,
        evaluation_history=list(assessment.evaluation_history or []),
        temporal_delta_seconds=assessment.temporal_delta_seconds,
        combined_uncertainty_seconds=assessment.combined_uncertainty_seconds,
        semantic_contradiction_score=assessment.semantic_contradiction_score,
        retrieval_similarity_score=assessment.retrieval_similarity_score,
        uncertainty_and_limitations=assessment.uncertainty_and_limitations,
        reasoning_trace=dict(assessment.reasoning_trace or {}),
        assessment_status=assessment.assessment_status,  # type: ignore[arg-type]
        reviewer_decision=assessment.reviewer_decision,
        reviewer_notes=assessment.reviewer_notes,
        review_history=list(assessment.review_history or []),
        created_at=as_utc(assessment.created_at) or assessment.created_at,
        updated_at=as_utc(assessment.updated_at) or assessment.updated_at,
    )


@router.post(
    "/cases/{case_id}/conflicts/analyze",
    response_model=ConflictAnalyzeResponse,
    status_code=status.HTTP_200_OK,
    summary="Analyze Case-Isolated Verified Relationships for Conflicts",
)
def analyze_case_conflicts_endpoint(
    case_id: int,
    payload: Optional[ConflictAnalyzeRequest] = None,
    db: Session = Depends(get_db),
) -> ConflictAnalyzeResponse:
    """Deterministically analyze verified relationships and corroboration gaps within one case."""
    _get_case_or_404(case_id, db)
    req = payload or ConflictAnalyzeRequest()
    cfg = ConflictDetectionConfig(
        detector_version=req.detector_version,
        include_corroboration_checks=req.include_corroboration_checks,
        ocr_confidence_threshold=req.ocr_confidence_threshold,
        temporal_margin_seconds=req.temporal_margin_seconds,
    )
    try:
        res = analyze_case_conflicts(
            db=db,
            case_id=case_id,
            relationship_ids=req.relationship_ids,
            config=cfg,
        )
        return ConflictAnalyzeResponse(
            case_id=res["case_id"],
            evaluated_relationships_count=res["evaluated_relationships_count"],
            skipped_ineligible_relationships_count=res["skipped_ineligible_relationships_count"],
            detected_count=res["detected_count"],
            requires_review_count=res["requires_review_count"],
            suppressed_count=res["suppressed_count"],
            insufficient_information_count=res["insufficient_information_count"],
            preserved_existing_decisions=res["preserved_existing_decisions"],
            preserved_analyst_decisions=res["preserved_analyst_decisions"],
            superseded_historical_assessments=res["superseded_historical_assessments"],
            detection_method=res["detection_method"],
            detector_version=res["detector_version"],
            assessments=[_serialize_conflict(a) for a in res["assessments"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/conflicts",
    response_model=ConflictListResponse,
    summary="List Conflict Assessments for Case (Paginated & Filtered)",
)
def list_case_conflicts_endpoint(
    case_id: int,
    relationship_id: Optional[int] = None,
    conflict_category: Optional[str] = None,
    decision_state: Optional[str] = None,
    severity: Optional[str] = None,
    assessment_status: Optional[str] = None,
    include_suppressed: bool = True,
    include_historical: bool = False,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> ConflictListResponse:
    """List conflict assessments strictly scoped to case_id."""
    _get_case_or_404(case_id, db)
    if skip < 0 or limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pagination parameters must satisfy skip >= 0 and 1 <= limit <= 200.",
        )
    try:
        res = list_case_conflicts(
            db=db,
            case_id=case_id,
            relationship_id=relationship_id,
            conflict_category=conflict_category,
            decision_state=decision_state,
            severity=severity,
            assessment_status=assessment_status,
            include_suppressed=include_suppressed,
            include_historical=include_historical,
            skip=skip,
            limit=limit,
        )
        return ConflictListResponse(
            case_id=res["case_id"],
            total=res["total"],
            skip=res["skip"],
            limit=res["limit"],
            summary=ConflictOverviewSummary(**res["summary"]) if res.get("summary") else None,
            items=[_serialize_conflict(a) for a in res["items"]],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/conflicts/{conflict_id}",
    response_model=ConflictDetailResponse,
    summary="Get Conflict Assessment Detail in Case",
)
def get_case_conflict_detail_endpoint(
    case_id: int,
    conflict_id: int,
    db: Session = Depends(get_db),
) -> ConflictDetailResponse:
    """Retrieve a single ConflictAssessment, linked relationship, claims, evidence provenance, and timestamps."""
    _get_case_or_404(case_id, db)
    try:
        detail = get_case_conflict_enriched_detail(
            db=db,
            case_id=case_id,
            conflict_id=conflict_id,
        )
        rel = detail["relationship"]
        return ConflictDetailResponse(
            assessment=_serialize_conflict(detail["assessment"]),
            relationship=_serialize_relationship(rel) if rel else None,
            involved_claims=detail["involved_claims"],
            involved_evidence=detail["involved_evidence"],
            temporal_observations=detail["temporal_observations"],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.patch(
    "/cases/{case_id}/conflicts/{conflict_id}/review",
    response_model=ConflictReviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit Audited Analyst Review for Conflict Assessment",
)
def review_case_conflict_endpoint(
    case_id: int,
    conflict_id: int,
    payload: ConflictReviewRequest,
    db: Session = Depends(get_db),
) -> ConflictReviewResponse:
    """Record an audited analyst decision (ACCEPTED, REJECTED, DEFERRED, INCONCLUSIVE) preserving history."""
    _get_case_or_404(case_id, db)
    try:
        res = review_case_conflict(
            db=db,
            case_id=case_id,
            conflict_id=conflict_id,
            review_decision=payload.review_decision,
            reviewer_attribution=payload.reviewer_attribution,
            reviewer_notes=payload.reviewer_notes,
        )
        return ConflictReviewResponse(
            assessment=_serialize_conflict(res["assessment"]),
            previous_assessment_status=res["previous_assessment_status"],  # type: ignore[arg-type]
            new_assessment_status=res["new_assessment_status"],  # type: ignore[arg-type]
            review_entry=res["review_entry"],
            attribution_authenticated=res["attribution_authenticated"],
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/workflow-summary",
    response_model=CaseWorkflowSummaryResponse,
    summary="Get Case Investigation Workflow Stage Counts",
)
def get_case_workflow_summary_endpoint(
    case_id: int,
    db: Session = Depends(get_db),
) -> CaseWorkflowSummaryResponse:
    """Return real persisted database counts across all 12 workflow stages for one case."""
    _get_case_or_404(case_id, db)
    try:
        summary = get_case_workflow_summary(db=db, case_id=case_id)
        return CaseWorkflowSummaryResponse(**summary)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
