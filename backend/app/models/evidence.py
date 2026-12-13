"""SQLAlchemy model representing an ingested digital evidence item."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Evidence(Base):
    """Digital evidence file with metadata and cryptographic provenance tracking."""

    __tablename__ = "evidence"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True)
    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), unique=True, index=True, nullable=False)
    file_type = Column(String(50), nullable=False, index=True)  # IMAGE, VIDEO, AUDIO, DOCUMENT, LOG
    file_size = Column(Integer, nullable=False, default=0)       # Size in bytes
    mime_type = Column(String(100), nullable=False)
    sha256_hash = Column(String(64), nullable=False, index=True)
    source_device = Column(String(255), nullable=True)
    original_timestamp = Column(DateTime(timezone=True), nullable=True)
    extracted_metadata = Column(JSON, nullable=True, default=dict)
    processing_status = Column(String(50), nullable=False, default="completed")
    uploaded_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("id", "case_id", name="uq_evidence_id_case"),
    )

    # Relationships
    case = relationship("Case", back_populates="evidence_items")
    provenance = relationship(
        "Provenance",
        back_populates="evidence",
        uselist=False,
        cascade="all, delete-orphan",
    )
    features = relationship(
        "ExtractedFeature",
        back_populates="evidence",
        uselist=False,
        cascade="all, delete-orphan",
    )
    embeddings = relationship(
        "EvidenceEmbedding",
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="EvidenceEmbedding.chunk_index.asc()",
    )
    processing_logs = relationship(
        "ProcessingLog",
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="ProcessingLog.id.asc()",
    )
    temporal_observations = relationship(
        "TemporalObservation",
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="TemporalObservation.id.asc()",
    )
    claims = relationship(
        "EvidenceClaim",
        back_populates="evidence",
        primaryjoin="Evidence.id == EvidenceClaim.evidence_id",
        foreign_keys="EvidenceClaim.evidence_id",
        cascade="all, delete-orphan",
        order_by="EvidenceClaim.id.asc()",
    )

    def __repr__(self) -> str:
        return (
            f"<Evidence(id={self.id}, file='{self.original_filename}', "
            f"type='{self.file_type}', hash='{self.sha256_hash[:8]}...')>"
        )
