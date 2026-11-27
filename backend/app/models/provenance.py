"""SQLAlchemy model for recording chain-of-custody and provenance history."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Provenance(Base):
    """Tracks acquisition method, timestamps, integrity status, and transformations."""

    __tablename__ = "provenance"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    acquisition_method = Column(String(100), nullable=False, default="manual_upload")
    acquisition_timestamp = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    source_description = Column(Text, nullable=True)
    transformation_history = Column(JSON, nullable=False, default=list)
    integrity_status = Column(String(50), nullable=False, default="verified")

    # Relationship
    evidence = relationship("Evidence", back_populates="provenance")

    def __repr__(self) -> str:
        return f"<Provenance(id={self.id}, evidence_id={self.evidence_id}, status='{self.integrity_status}')>"
