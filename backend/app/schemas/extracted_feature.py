"""Pydantic schemas for extracted evidence features."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class ExtractionTriggerRequest(BaseModel):
    """Optional payload when manually requesting feature extraction."""

    reextract: bool = Field(
        default=False,
        description="If True, re-runs extraction and overwrites previous features.",
    )


class ExtractionStatusResponse(BaseModel):
    """Schema returned for feature extraction status queries."""

    evidence_id: int
    modality: Optional[str] = None
    extraction_status: str = Field(
        description="Status of extraction: 'completed', 'partial', 'failed', or 'pending'"
    )
    extraction_timestamp: Optional[datetime] = None
    errors: List[str] = Field(default_factory=list)
    extractor_service: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ExtractedFeatureResponse(BaseModel):
    """Full schema for retrieved extracted features."""

    id: int
    evidence_id: int
    modality: str
    extraction_status: str
    extraction_timestamp: datetime
    extracted_features: Dict[str, Any]
    errors: List[str] = Field(default_factory=list)
    extractor_service: str

    model_config = ConfigDict(from_attributes=True)
