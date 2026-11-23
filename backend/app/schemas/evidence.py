"""Pydantic schemas for forensic evidence validation and responses."""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class EvidenceBase(BaseModel):
    """Base evidence properties."""

    filename: str
    source: Optional[str] = None
    notes: Optional[str] = None


class EvidenceCreate(EvidenceBase):
    """Schema for creating a new evidence record."""

    file_path: str
    sha256_hash: str = Field(min_length=64, max_length=64, pattern=r"^[a-fA-F0-9]{64}$")
    mime_type: str
    file_size_bytes: int = Field(ge=0)


class EvidenceResponse(EvidenceBase):
    """Schema for returning evidence details to API clients."""

    id: int
    file_path: str
    sha256_hash: str
    mime_type: str
    file_size_bytes: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
