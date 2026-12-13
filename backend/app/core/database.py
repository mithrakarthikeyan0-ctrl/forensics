"""SQLite Database setup and session management using SQLAlchemy."""

import os
from pathlib import Path
import sqlite3
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.config import settings

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_REAL_PROJECT_DBS = {
    (_PROJECT_ROOT / "forensics.db").resolve(),
    (_PROJECT_ROOT / "backend" / "forensics.db").resolve(),
}
_REAL_DATA_DIR = (_PROJECT_ROOT / "data").resolve()
_REAL_UPLOADS_DIR = (_REAL_DATA_DIR / "uploads").resolve()


def _is_isolated_mode_enforced() -> bool:
    env_mode = (os.environ.get("ENVIRONMENT") or settings.ENVIRONMENT or "").strip().lower()
    req_flag = os.environ.get("FORENSICS_REQUIRE_ISOLATED_DB", "").strip().lower()
    return env_mode in ("testing", "demo") or req_flag in ("1", "true", "yes")


def assert_isolated_environment_safety(
    database_url: str | None = None,
    upload_dir: str | None = None,
) -> None:
    """Fail closed if testing/demo mode resolves to real project forensics.db or data/uploads."""
    if not _is_isolated_mode_enforced():
        return

    eff_url = (database_url if database_url is not None else settings.DATABASE_URL) or ""
    if not str(eff_url).strip():
        raise RuntimeError("ISOLATION VIOLATION: DATABASE_URL cannot be blank in isolated mode.")

    parsed = make_url(eff_url)
    if parsed.drivername.startswith("sqlite") and parsed.database and parsed.database != ":memory:":
        resolved_db = Path(parsed.database).resolve()
        if resolved_db in _REAL_PROJECT_DBS:
            raise RuntimeError(
                f"ISOLATION VIOLATION: {settings.ENVIRONMENT!r} mode cannot target real project DB '{resolved_db}'."
            )

    eff_upload = upload_dir if upload_dir is not None else settings.UPLOAD_DIR
    if eff_upload is None or not str(eff_upload).strip():
        raise RuntimeError("ISOLATION VIOLATION: UPLOAD_DIR cannot be blank in isolated mode.")
    resolved_upload = Path(str(eff_upload)).resolve()
    if resolved_upload == _REAL_UPLOADS_DIR or resolved_upload.is_relative_to(_REAL_UPLOADS_DIR):
        raise RuntimeError(
            f"ISOLATION VIOLATION: {settings.ENVIRONMENT!r} mode cannot target real uploads '{resolved_upload}'."
        )


@event.listens_for(Engine, "connect")
def _enforce_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
    """Ensure SQLite enforces foreign key constraints on every new connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

def create_configured_engine(database_url: str):
    """Create a SQLAlchemy engine honoring SQLite thread settings and config flags."""
    if not database_url or not str(database_url).strip():
        raise ValueError("DATABASE_URL must be explicitly non-empty.")
    assert_isolated_environment_safety(database_url=database_url)
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(
        database_url,
        connect_args=connect_args,
        echo=(settings.ENVIRONMENT == "development"),
    )


engine = create_configured_engine(settings.DATABASE_URL)

# Create a session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _engines_target_same_database(existing_engine: Engine, database_url: str) -> bool:
    """Compare SQLAlchemy URLs canonically (resolving file-backed SQLite paths)."""
    target_url = make_url(database_url)
    if existing_engine.url.drivername != target_url.drivername:
        return False
    if target_url.drivername.startswith("sqlite"):
        cur_db = existing_engine.url.database
        tgt_db = target_url.database
        if not cur_db or not tgt_db or cur_db == ":memory:" or tgt_db == ":memory:":
            return cur_db == tgt_db
        return Path(cur_db).resolve() == Path(tgt_db).resolve()
    return str(existing_engine.url) == str(target_url)


def _block_stale_engine_connect(dbapi_connection, connection_record) -> None:
    """Prevent a disposed/replaced Engine instance from opening new database connections."""
    raise RuntimeError("Attempted connection on stale/replaced SQLAlchemy Engine.")


def configure_database(database_url: str) -> Engine:
    """Explicitly rebind engine and SessionLocal in-place across existing imported references."""
    global engine
    if _engines_target_same_database(engine, database_url):
        SessionLocal.configure(bind=engine)
        return engine

    old_engine = engine
    old_engine.dispose()
    if not event.contains(old_engine, "connect", _block_stale_engine_connect):
        event.listen(old_engine, "connect", _block_stale_engine_connect)

    new_engine = create_configured_engine(database_url)
    engine = new_engine
    SessionLocal.configure(bind=new_engine)
    return new_engine

# Declarative base class for SQLAlchemy models
Base = declarative_base()


def init_db() -> None:
    """Initialize database tables from registered SQLAlchemy models."""
    assert_isolated_environment_safety(database_url=str(engine.url), upload_dir=settings.UPLOAD_DIR)
    from app.models.case import Case  # noqa: F401
    from app.models.evidence import Evidence  # noqa: F401
    from app.models.provenance import Provenance  # noqa: F401
    from app.models.processing_log import ProcessingLog  # noqa: F401
    from app.models.extracted_feature import ExtractedFeature  # noqa: F401
    from app.models.evidence_embedding import EvidenceEmbedding  # noqa: F401
    from app.models.temporal import ClockOffsetEstimate, TemporalObservation  # noqa: F401
    from app.models.conflict import (  # noqa: F401
        ClaimExtractionObservation,
        ConflictAssessment,
        EvidenceClaim,
        EvidenceRelationship,
        RelationshipCandidate,
        RelationshipVerification,
        install_sqlite_conflict_guards,
        migrate_legacy_conflict_assessments_sqlite,
        migrate_legacy_evidence_claims_sqlite,
    )

    if engine.dialect.name == "sqlite":
        migrate_legacy_evidence_claims_sqlite(engine)
        migrate_legacy_conflict_assessments_sqlite(engine)
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            install_sqlite_conflict_guards(conn)


def get_db():
    """FastAPI dependency that yields an independent database session per request.

    Ensures the session is cleanly closed even if an exception occurs.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
