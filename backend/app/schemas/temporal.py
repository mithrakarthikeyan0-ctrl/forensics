"""Pydantic schemas for Milestone 2D temporal extraction, clock analysis, and timeline alignment."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


TEMPORAL_ALIGNMENT_DISCLAIMER = (
    "Forensic Notice: Clock-corrected timestamps are provenance-tracked estimates derived "
    "from reference anchor pairs and carry explicit uncertainty intervals. Original raw "
    "timestamps remain preserved and unmodified for judicial verification."
)


class TemporalExtractRequest(BaseModel):
    """Payload to extract temporal observations for all or specific evidence items in a case."""

    evidence_ids: Optional[List[int]] = Field(
        default=None,
        description="Optional list of evidence IDs within the case. Defaults to all evidence in the case.",
    )


class TemporalExtractResponse(BaseModel):
    """Summary returned after temporal extraction."""

    case_id: int
    processed_evidence_count: int
    newly_extracted_observations: int
    preserved_existing_observations: int


class AnchorInput(BaseModel):
    """Single reference-to-device timestamp anchor pair for clock offset/drift modeling."""

    observation_id: Optional[int] = Field(
        default=None,
        description="Existing TemporalObservation ID in this case providing device time.",
    )
    device_time_raw: Optional[str] = Field(
        default=None,
        description="Explicit device-reported timestamp string (if observation_id omitted).",
    )
    reference_time_raw: str = Field(
        ...,
        min_length=1,
        description="Authoritative reference UTC (or offset-aware) timestamp string.",
    )
    label: Optional[str] = Field(default=None, description="Human-readable description of anchor event.")


class DeviceAnchorSpecification(BaseModel):
    """Group of reference anchor pairs for modeling one device or evidence source."""

    device_identifier: str = Field(..., min_length=1)
    reference_source: str = Field(default="ANALYST_REFERENCE_ANCHOR", min_length=1)
    anchors: List[AnchorInput] = Field(default_factory=list)


class TemporalAlignRequest(BaseModel):
    """Payload to run temporal normalization and clock-offset/drift alignment for a case."""

    anchor_specifications: Optional[List[DeviceAnchorSpecification]] = Field(
        default=None,
        description="Optional explicit reference anchor specifications per device.",
    )
    target_devices: Optional[List[str]] = Field(
        default=None,
        description="Devices requiring clock calibration (marked INSUFFICIENT_ANCHORS if no anchors exist).",
    )
    auto_detect_gps_anchors: bool = Field(
        default=True,
        description="Automatically derive measured anchor pairs when EXIF GPS UTC and camera EXIF times coexist.",
    )


class TemporalAlignResponse(BaseModel):
    """Summary of a temporal alignment run."""

    case_id: int
    total_observations_evaluated: int
    active_clock_models: int
    status_breakdown: Dict[str, int]
    clock_estimate_ids: List[int]
    disclaimer: str = Field(default=TEMPORAL_ALIGNMENT_DISCLAIMER)


class TemporalObservationResponse(BaseModel):
    """Serialized TemporalObservation with associated evidence metadata."""

    id: int
    evidence_id: int
    case_id: int
    original_filename: Optional[str] = None
    file_type: Optional[str] = None
    record_index: int
    timestamp_raw: str
    timestamp_type: str
    source_field: str
    source_identifier: Optional[str] = None
    event_description: Optional[str] = None
    timezone_original: Optional[str] = None
    timezone_status: str
    timestamp_utc: Optional[datetime] = None
    timestamp_precision: str
    clock_estimate_id: Optional[int] = None
    clock_offset_seconds: Optional[float] = None
    clock_drift_rate: Optional[float] = None
    uncertainty_seconds: Optional[float] = None
    aligned_timestamp_utc: Optional[datetime] = None
    alignment_status: str
    extraction_method: str
    confidence_score: float
    reliability_metadata: Dict[str, Any]
    alignment_history: List[Dict[str, Any]]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClockEstimateResponse(BaseModel):
    """Serialized ClockOffsetEstimate with derived drift rate in s/day."""

    id: int
    case_id: int
    device_identifier: str
    reference_source: str
    model_type: str
    measurement_kind: str
    estimation_method: str
    offset_seconds: Optional[float] = None
    drift_rate_sps: Optional[float] = None
    drift_rate_sec_per_day: Optional[float] = None
    reference_epoch_utc: Optional[datetime] = None
    anchor_count: int
    supporting_anchors: List[Dict[str, Any]]
    residual_error_seconds: Optional[float] = None
    uncertainty_seconds: Optional[float] = None
    is_active: bool
    notes: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TemporalTimelineResponse(BaseModel):
    """Unified chronological timeline response for an investigation case."""

    case_id: int
    total_observations: int
    aligned_or_normalized_count: int
    unresolved_count: int
    timeline: List[TemporalObservationResponse]
    disclaimer: str = Field(default=TEMPORAL_ALIGNMENT_DISCLAIMER)
