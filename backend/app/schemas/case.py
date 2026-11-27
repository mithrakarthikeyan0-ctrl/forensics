"""Pydantic schemas for Case validation and serialization."""

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class CaseBase(BaseModel):
    """Base schema for Case properties."""

    case_name: str = Field(min_length=1, max_length=255, description="Investigation case name")
    description: Optional[str] = Field(default=None, description="Detailed case background or hypothesis")
    status: Optional[str] = Field(default="active", max_length=50, description="Case lifecycle status")


class CaseCreate(BaseModel):
    """Schema for creating a new Case."""

    case_name: str = Field(min_length=1, max_length=255)
    case_number: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Unique case identifier (auto-generated if omitted)",
    )
    description: Optional[str] = None
    status: Optional[str] = "active"


class CaseUpdate(BaseModel):
    """Schema for updating an existing Case."""

    case_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    status: Optional[str] = Field(default=None, max_length=50)


class CaseResponse(CaseBase):
    """Schema for returning case summary."""

    id: int
    case_number: str
    created_at: datetime
    updated_at: datetime
    evidence_count: int = Field(default=0, description="Total ingested evidence items in this case")

    model_config = ConfigDict(from_attributes=True)


class CaseDetailResponse(CaseBase):
    """Schema for returning detailed case with associated evidence list."""

    id: int
    case_number: str
    created_at: datetime
    updated_at: datetime
    evidence_items: List["EvidenceResponse"] = []

    model_config = ConfigDict(from_attributes=True)


# Avoid circular import by referencing string
from app.schemas.evidence import EvidenceResponse  # noqa: E402
CaseDetailResponse.model_rebuild()
