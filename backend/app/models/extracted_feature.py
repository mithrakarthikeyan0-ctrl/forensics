"""SQLAlchemy model for persisting multimodal evidence features."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class ExtractedFeature(Base):
    """Structured forensic features extracted from an evidence item."""

    __tablename__ = "extracted_features"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    modality = Column(String(50), nullable=False, index=True)  # image, document, log, etc.
    extracted_features = Column(JSON, nullable=False, default=dict)
    extraction_status = Column(
        String(50), nullable=False, default="completed", index=True
    )  # completed, partial, failed
    extraction_timestamp = Column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    errors = Column(JSON, nullable=True, default=list)
    extractor_service = Column(
        String(100), nullable=False, default="milestone_2a_extractor_v1"
    )

    # Relationship back to Evidence
    evidence = relationship("Evidence", back_populates="features")

    def __repr__(self) -> str:
        return (
            f"<ExtractedFeature(id={self.id}, evidence_id={self.evidence_id}, "
            f"modality='{self.modality}', status='{self.extraction_status}')>"
        )
