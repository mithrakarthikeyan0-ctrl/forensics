"""Unit and integration tests for backend health check endpoint."""

from fastapi.testclient import TestClient
from app.main import app
from app.core.database import SessionLocal
from app.api.v1.endpoints.health import check_health


def test_health_check_function():
    """Unit test for the check_health endpoint function directly."""
    db = SessionLocal()
    try:
        response = check_health(db=db)
        assert response.status == "ok"
        assert response.database == "connected"
        assert "Provenance-Aware" in response.app_name
        assert response.version == "0.1.0"
    finally:
        db.close()
