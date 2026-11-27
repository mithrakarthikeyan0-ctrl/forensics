"""SQLAlchemy model for logging every ingestion and processing stage."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class ProcessingLog(Base):
    """Audit log tracking operations performed on an evidence item."""

    __tablename__ = "processing_logs"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    processing_stage = Column(String(100), nullable=False)
    status = Column(String(50), nullable=False)  # success, warning, error
    message = Column(Text, nullable=False)
    timestamp = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationship
    evidence = relationship("Evidence", back_populates="processing_logs")

    def __repr__(self) -> str:
        return (
            f"<ProcessingLog(id={self.id}, stage='{self.processing_stage}', "
            f"status='{self.status}', time='{self.timestamp}')>"
        )
