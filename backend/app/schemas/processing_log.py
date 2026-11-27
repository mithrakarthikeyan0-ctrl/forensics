"""Pydantic schemas for ProcessingLog entries."""

from datetime import datetime
from pydantic import BaseModel, ConfigDict


class ProcessingLogResponse(BaseModel):
    """Schema for returning processing audit log entries."""

    id: int
    evidence_id: int
    processing_stage: str
    status: str
    message: str
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)
