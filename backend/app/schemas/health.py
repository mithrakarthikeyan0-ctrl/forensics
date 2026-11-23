"""Pydantic schemas for API health and diagnostics."""

from datetime import datetime, timezone
from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Schema for health-check response."""

    status: str = Field(default="ok", description="Overall health status")
    app_name: str = Field(description="Name of the application")
    version: str = Field(description="Current API version")
    database: str = Field(description="Database connectivity status")
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp of the check",
    )
