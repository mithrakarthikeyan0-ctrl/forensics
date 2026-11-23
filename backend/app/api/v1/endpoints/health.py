"""Health check endpoint to verify backend status and database connectivity."""

from fastapi import APIRouter, Depends, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.schemas.health import HealthResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Service Health Check",
    description="Returns the operational status of the API service and verifies database connectivity.",
)
def check_health(db: Session = Depends(get_db)) -> HealthResponse:
    """Verify system health and database accessibility."""
    db_status = "connected"
    try:
        # Run a simple ping query on SQLite
        db.execute(text("SELECT 1"))
    except Exception as e:
        db_status = f"error: {str(e)}"

    return HealthResponse(
        status="ok" if db_status == "connected" else "degraded",
        app_name=settings.PROJECT_NAME,
        version=settings.VERSION,
        database=db_status,
    )
