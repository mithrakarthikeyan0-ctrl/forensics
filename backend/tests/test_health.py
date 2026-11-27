"""Unit and integration tests for backend health check endpoint."""

from app.core.database import SessionLocal, init_db
from app.api.v1.endpoints.health import check_health


def test_database_initialization():
    """Verify that init_db executes cleanly and creates tables."""
    init_db()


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
