"""SQLAlchemy model representing an investigation Case."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Case(Base):
    """Investigation case container holding multimodal evidence items."""

    __tablename__ = "cases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_number = Column(String(64), unique=True, index=True, nullable=False)
    case_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), default="active", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    # Relationships
    evidence_items = relationship(
        "Evidence",
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="Evidence.id.desc()",
    )
    temporal_observations = relationship(
        "TemporalObservation",
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="TemporalObservation.id.asc()",
    )
    clock_estimates = relationship(
        "ClockOffsetEstimate",
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="ClockOffsetEstimate.id.desc()",
    )
    evidence_claims = relationship(
        "EvidenceClaim",
        back_populates="case",
        primaryjoin="Case.id == EvidenceClaim.case_id",
        foreign_keys="EvidenceClaim.case_id",
        cascade="all, delete-orphan",
        order_by="EvidenceClaim.id.asc()",
    )
    evidence_relationships = relationship(
        "EvidenceRelationship",
        back_populates="case",
        primaryjoin="Case.id == EvidenceRelationship.case_id",
        foreign_keys="EvidenceRelationship.case_id",
        cascade="all, delete-orphan",
        order_by="EvidenceRelationship.id.asc()",
    )
    relationship_candidates = relationship(
        "RelationshipCandidate",
        back_populates="case",
        primaryjoin="Case.id == RelationshipCandidate.case_id",
        foreign_keys="RelationshipCandidate.case_id",
        cascade="all, delete-orphan",
        order_by="RelationshipCandidate.id.asc()",
    )
    relationship_verifications = relationship(
        "RelationshipVerification",
        back_populates="case",
        primaryjoin="Case.id == RelationshipVerification.case_id",
        foreign_keys="RelationshipVerification.case_id",
        cascade="all, delete-orphan",
        order_by="RelationshipVerification.id.asc()",
    )
    conflict_assessments = relationship(
        "ConflictAssessment",
        back_populates="case",
        primaryjoin="Case.id == ConflictAssessment.case_id",
        foreign_keys="ConflictAssessment.case_id",
        cascade="all, delete-orphan",
        order_by="ConflictAssessment.id.desc()",
    )

    def __repr__(self) -> str:
        return f"<Case(id={self.id}, number='{self.case_number}', name='{self.case_name}')>"
