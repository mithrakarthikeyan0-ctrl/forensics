"""SQLAlchemy models for provenance-aware temporal observations and clock offset/drift estimates."""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class ClockOffsetEstimate(Base):
    """Estimated or measured clock offset and drift model for a device or evidence source."""

    __tablename__ = "clock_offset_estimates"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_identifier = Column(String(255), nullable=False, index=True)
    reference_source = Column(String(255), nullable=False)
    model_type = Column(String(32), nullable=False, index=True)  # OFFSET_ONLY, OFFSET_AND_DRIFT, INSUFFICIENT, INCONSISTENT
    measurement_kind = Column(String(32), nullable=False, default="ESTIMATED")  # MEASURED, ESTIMATED
    estimation_method = Column(String(64), nullable=False)
    offset_seconds = Column(Float, nullable=True)
    drift_rate_sps = Column(Float, nullable=True)  # seconds per second (dimensionless)
    reference_epoch_utc = Column(DateTime(timezone=True), nullable=True)
    anchor_count = Column(Integer, nullable=False, default=0)
    supporting_anchors = Column(JSON, nullable=False, default=list)
    residual_error_seconds = Column(Float, nullable=True)
    uncertainty_seconds = Column(Float, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationships
    case = relationship("Case", back_populates="clock_estimates")
    aligned_observations = relationship(
        "TemporalObservation",
        back_populates="clock_estimate",
    )

    def __repr__(self) -> str:
        return (
            f"<ClockOffsetEstimate(id={self.id}, case_id={self.case_id}, "
            f"device='{self.device_identifier}', model='{self.model_type}', "
            f"offset={self.offset_seconds})>"
        )


class TemporalObservation(Base):
    """Provenance-preserving temporal observation linked to an evidence asset and case."""

    __tablename__ = "temporal_observations"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    record_index = Column(Integer, nullable=False, default=0)
    timestamp_raw = Column(String(255), nullable=False)
    timestamp_type = Column(String(50), nullable=False, index=True)
    source_field = Column(String(100), nullable=False, index=True)
    source_identifier = Column(String(255), nullable=True, index=True)
    event_description = Column(Text, nullable=True)

    # Timezone & UTC normalization fields (raw string is never mutated)
    timezone_original = Column(String(64), nullable=True)
    timezone_status = Column(String(32), nullable=False, default="UNKNOWN", index=True)
    timestamp_utc = Column(DateTime(timezone=True), nullable=True, index=True)
    timestamp_precision = Column(String(32), nullable=False, default="SECOND")

    # Clock offset / drift alignment fields
    clock_estimate_id = Column(
        Integer,
        ForeignKey("clock_offset_estimates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    clock_offset_seconds = Column(Float, nullable=True)
    clock_drift_rate = Column(Float, nullable=True)
    uncertainty_seconds = Column(Float, nullable=True)
    aligned_timestamp_utc = Column(DateTime(timezone=True), nullable=True, index=True)
    alignment_status = Column(
        String(32),
        nullable=False,
        default="UNPROCESSED",
        index=True,
    )

    # Provenance & reliability tracking
    extraction_method = Column(String(64), nullable=False, default="extracted")
    confidence_score = Column(Float, nullable=False, default=1.0)
    reliability_metadata = Column(JSON, nullable=False, default=dict)
    alignment_history = Column(JSON, nullable=False, default=list)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    # Relationships
    evidence = relationship("Evidence", back_populates="temporal_observations")
    case = relationship("Case", back_populates="temporal_observations")
    clock_estimate = relationship("ClockOffsetEstimate", back_populates="aligned_observations")

    # Idempotency constraint preserving multiple observations per evidence item
    __table_args__ = (
        UniqueConstraint(
            "evidence_id",
            "source_field",
            "record_index",
            "timestamp_raw",
            name="uq_temporal_obs_evidence_field_idx_raw",
        ),
        UniqueConstraint(
            "id",
            "case_id",
            "evidence_id",
            name="uq_temporal_obs_id_case_ev",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<TemporalObservation(id={self.id}, evidence_id={self.evidence_id}, "
            f"field='{self.source_field}', raw='{self.timestamp_raw}', "
            f"status='{self.alignment_status}')>"
        )
