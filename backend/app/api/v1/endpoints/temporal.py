"""Case-isolated REST endpoints for temporal extraction, alignment, timeline, and clock analysis."""

from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.temporal import ClockOffsetEstimate, TemporalObservation
from app.schemas.temporal import (
    ClockEstimateResponse,
    TEMPORAL_ALIGNMENT_DISCLAIMER,
    TemporalAlignRequest,
    TemporalAlignResponse,
    TemporalExtractRequest,
    TemporalExtractResponse,
    TemporalObservationResponse,
    TemporalTimelineResponse,
)
from app.services.temporal.alignment_engine import align_case_temporal_observations
from app.services.temporal.extractor import extract_case_temporal_observations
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


def _serialize_observation(obs: TemporalObservation, ev: Evidence) -> TemporalObservationResponse:
    return TemporalObservationResponse(
        id=obs.id,
        evidence_id=obs.evidence_id,
        case_id=obs.case_id,
        original_filename=ev.original_filename,
        file_type=ev.file_type,
        record_index=obs.record_index,
        timestamp_raw=obs.timestamp_raw,
        timestamp_type=obs.timestamp_type,
        source_field=obs.source_field,
        source_identifier=obs.source_identifier,
        event_description=obs.event_description,
        timezone_original=obs.timezone_original,
        timezone_status=obs.timezone_status,
        timestamp_utc=as_utc(obs.timestamp_utc),
        timestamp_precision=obs.timestamp_precision,
        clock_estimate_id=obs.clock_estimate_id,
        clock_offset_seconds=obs.clock_offset_seconds,
        clock_drift_rate=obs.clock_drift_rate,
        uncertainty_seconds=obs.uncertainty_seconds,
        aligned_timestamp_utc=as_utc(obs.aligned_timestamp_utc),
        alignment_status=obs.alignment_status,
        extraction_method=obs.extraction_method,
        confidence_score=obs.confidence_score,
        reliability_metadata=obs.reliability_metadata or {},
        alignment_history=obs.alignment_history or [],
        created_at=as_utc(obs.created_at) or obs.created_at,
    )


def _query_case_observations(
    db: Session,
    case_id: int,
    evidence_id: Optional[int] = None,
    file_type: Optional[str] = None,
    source_field: Optional[str] = None,
    alignment_status: Optional[str] = None,
    timezone_status: Optional[str] = None,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
) -> List[TemporalObservationResponse]:
    """Query TemporalObservation joined with Evidence strictly scoped to case_id."""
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
        db.query(TemporalObservation, Evidence)
        .join(Evidence, TemporalObservation.evidence_id == Evidence.id)
        .filter(
            TemporalObservation.case_id == case_id,
            Evidence.case_id == case_id,
        )
    )

    if evidence_id is not None:
        q = q.filter(TemporalObservation.evidence_id == evidence_id)
    if file_type:
        q = q.filter(func.upper(Evidence.file_type) == file_type.upper())
    if source_field:
        q = q.filter(TemporalObservation.source_field == source_field)
    if alignment_status:
        q = q.filter(TemporalObservation.alignment_status == alignment_status.upper())
    if timezone_status:
        q = q.filter(TemporalObservation.timezone_status == timezone_status.upper())

    effective_ts = func.coalesce(
        TemporalObservation.aligned_timestamp_utc,
        TemporalObservation.timestamp_utc,
    )
    if start_utc is not None:
        q = q.filter(effective_ts >= as_utc(start_utc))
    if end_utc is not None:
        q = q.filter(effective_ts <= as_utc(end_utc))

    rows = q.all()
    items = [_serialize_observation(obs, ev) for obs, ev in rows]

    # Sort chronologically by aligned_timestamp_utc -> timestamp_utc; unresolved placed at end deterministically
    def _sort_key(item: TemporalObservationResponse):
        dt = item.aligned_timestamp_utc or item.timestamp_utc
        return (1 if dt is None else 0, dt or datetime.max.replace(tzinfo=None).replace(tzinfo=as_utc(item.created_at).tzinfo), item.id)

    items.sort(key=_sort_key)
    return items


@router.post(
    "/cases/{case_id}/temporal/extract",
    response_model=TemporalExtractResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract Temporal Observations for Case Evidence",
)
def extract_case_temporal_endpoint(
    case_id: int,
    payload: Optional[TemporalExtractRequest] = None,
    db: Session = Depends(get_db),
) -> TemporalExtractResponse:
    """Extract and preserve raw/normalized timestamps across evidence files in a case."""
    _get_case_or_404(case_id, db)
    eff_payload = payload or TemporalExtractRequest()
    try:
        res = extract_case_temporal_observations(
            db=db,
            case_id=case_id,
            evidence_ids=eff_payload.evidence_ids,
        )
        return TemporalExtractResponse(**res)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/temporal/observations",
    response_model=List[TemporalObservationResponse],
    summary="List Temporal Observations for Case",
)
def list_case_temporal_observations_endpoint(
    case_id: int,
    evidence_id: Optional[int] = None,
    file_type: Optional[str] = None,
    source_field: Optional[str] = None,
    alignment_status: Optional[str] = None,
    timezone_status: Optional[str] = None,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
    db: Session = Depends(get_db),
) -> List[TemporalObservationResponse]:
    """List raw and aligned temporal observations belonging strictly to the requested case."""
    _get_case_or_404(case_id, db)
    return _query_case_observations(
        db=db,
        case_id=case_id,
        evidence_id=evidence_id,
        file_type=file_type,
        source_field=source_field,
        alignment_status=alignment_status,
        timezone_status=timezone_status,
        start_utc=start_utc,
        end_utc=end_utc,
    )


@router.post(
    "/cases/{case_id}/temporal/align",
    response_model=TemporalAlignResponse,
    status_code=status.HTTP_200_OK,
    summary="Run Case-Level Temporal & Clock Alignment",
)
def align_case_temporal_endpoint(
    case_id: int,
    payload: Optional[TemporalAlignRequest] = None,
    db: Session = Depends(get_db),
) -> TemporalAlignResponse:
    """Compute clock offset/drift estimates and align normalized case timestamps."""
    _get_case_or_404(case_id, db)
    eff_payload = payload or TemporalAlignRequest()
    try:
        specs = (
            [s.model_dump() for s in eff_payload.anchor_specifications]
            if eff_payload.anchor_specifications
            else None
        )
        res = align_case_temporal_observations(
            db=db,
            case_id=case_id,
            anchor_specifications=specs,
            target_devices=eff_payload.target_devices,
            auto_detect_gps_anchors=eff_payload.auto_detect_gps_anchors,
        )
        return TemporalAlignResponse(**res)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get(
    "/cases/{case_id}/temporal/timeline",
    response_model=TemporalTimelineResponse,
    summary="Get Unified Chronological Case Timeline",
)
def get_case_temporal_timeline_endpoint(
    case_id: int,
    evidence_id: Optional[int] = None,
    file_type: Optional[str] = None,
    source_field: Optional[str] = None,
    alignment_status: Optional[str] = None,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
    db: Session = Depends(get_db),
) -> TemporalTimelineResponse:
    """Retrieve the unified chronological timeline for a case with filtering support."""
    _get_case_or_404(case_id, db)
    items = _query_case_observations(
        db=db,
        case_id=case_id,
        evidence_id=evidence_id,
        file_type=file_type,
        source_field=source_field,
        alignment_status=alignment_status,
        start_utc=start_utc,
        end_utc=end_utc,
    )
    resolved_count = sum(
        1 for it in items if (it.aligned_timestamp_utc is not None or it.timestamp_utc is not None)
    )
    return TemporalTimelineResponse(
        case_id=case_id,
        total_observations=len(items),
        aligned_or_normalized_count=resolved_count,
        unresolved_count=len(items) - resolved_count,
        timeline=items,
        disclaimer=TEMPORAL_ALIGNMENT_DISCLAIMER,
    )


@router.get(
    "/cases/{case_id}/temporal/clock-analysis",
    response_model=List[ClockEstimateResponse],
    summary="Get Clock Offset and Drift Estimates for Case",
)
def get_case_clock_analysis_endpoint(
    case_id: int,
    active_only: bool = False,
    db: Session = Depends(get_db),
) -> List[ClockEstimateResponse]:
    """List active and historical clock offset/drift models for devices in this case."""
    _get_case_or_404(case_id, db)
    q = db.query(ClockOffsetEstimate).filter(ClockOffsetEstimate.case_id == case_id)
    if active_only:
        q = q.filter(ClockOffsetEstimate.is_active.is_(True))
    rows = q.order_by(ClockOffsetEstimate.id.desc()).all()

    results: List[ClockEstimateResponse] = []
    for r in rows:
        drift_per_day = (
            round(r.drift_rate_sps * 86400.0, 4) if r.drift_rate_sps is not None else None
        )
        results.append(
            ClockEstimateResponse(
                id=r.id,
                case_id=r.case_id,
                device_identifier=r.device_identifier,
                reference_source=r.reference_source,
                model_type=r.model_type,
                measurement_kind=r.measurement_kind,
                estimation_method=r.estimation_method,
                offset_seconds=r.offset_seconds,
                drift_rate_sps=r.drift_rate_sps,
                drift_rate_sec_per_day=drift_per_day,
                reference_epoch_utc=as_utc(r.reference_epoch_utc),
                anchor_count=r.anchor_count,
                supporting_anchors=r.supporting_anchors or [],
                residual_error_seconds=r.residual_error_seconds,
                uncertainty_seconds=r.uncertainty_seconds,
                is_active=r.is_active,
                notes=r.notes,
                created_at=as_utc(r.created_at) or r.created_at,
            )
        )
    return results
