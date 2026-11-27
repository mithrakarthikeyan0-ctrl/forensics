"""Pydantic schemas for Provenance chain-of-custody data."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict


class ProvenanceResponse(BaseModel):
    """Schema for returning evidence provenance and acquisition records."""

    id: int
    evidence_id: int
    acquisition_method: str
    acquisition_timestamp: datetime
    source_description: Optional[str] = None
    transformation_history: List[Dict[str, Any]] = []
    integrity_status: str

    model_config = ConfigDict(from_attributes=True)
