"""SQLAlchemy model for ingested forensic evidence and cryptographic provenance."""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Integer, String, Text
from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Evidence(Base):
    """Represents a forensic evidence item with cryptographic hash and metadata."""

    __tablename__ = "evidence"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    filename = Column(String(255), nullable=False)
    file_path = Column(String(1024), nullable=False)
    sha256_hash = Column(String(64), nullable=False, unique=True, index=True)
    mime_type = Column(String(100), nullable=False, default="application/octet-stream")
    file_size_bytes = Column(Integer, nullable=False, default=0)
    source = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    def __repr__(self) -> str:
        return f"<Evidence(id={self.id}, filename='{self.filename}', sha256='{self.sha256_hash[:8]}...')>"
