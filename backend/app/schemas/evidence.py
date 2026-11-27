"""Pydantic schemas for Evidence validation, serialization, and verification."""

from datetime import datetime
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict, Field


class EvidenceBase(BaseModel):
    """Base properties for an evidence item."""

    original_filename: str
    file_type: str
    file_size: int
    mime_type: str
    source_device: Optional[str] = None
    original_timestamp: Optional[datetime] = None


class EvidenceResponse(EvidenceBase):
    """Schema for returning evidence details."""

    id: int
    case_id: int
    stored_filename: str
    sha256_hash: str
    extracted_metadata: Optional[Dict[str, Any]] = None
    processing_status: str
    uploaded_at: datetime

    model_config = ConfigDict(from_attributes=True)


class EvidenceVerifyResponse(BaseModel):
    """Schema returned after cryptographic integrity verification."""

    evidence_id: int
    original_filename: str
    stored_filename: str
    original_sha256: str
    recalculated_sha256: str
    integrity_status: str = Field(description="'verified' if hashes match, 'compromised' otherwise")
    matches: bool
    verified_at: datetime
    message: str
