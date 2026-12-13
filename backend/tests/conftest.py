"""Mandatory pytest database and upload directory isolation with hard safety guards."""

import os
import sys
import tempfile
from pathlib import Path
from typing import Generator
import pytest
from sqlalchemy.orm import Session

# Canonical project paths that pytest must NEVER touch
_TESTS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _TESTS_DIR.parent
_PROJECT_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))
REAL_PROJECT_DB = (_PROJECT_ROOT / "forensics.db").resolve()
REAL_BACKEND_DB = (_PROJECT_ROOT / "backend" / "forensics.db").resolve()
REAL_DATA_DIR = (_PROJECT_ROOT / "data").resolve()
REAL_UPLOADS_DIR = (REAL_DATA_DIR / "uploads").resolve()
_UNSET = object()

# Session-scoped isolated temporary root created once before any test or app import initializes DB connections
if "_FORENSICS_PYTEST_TEMP_ROOT" in os.environ:
    _TEMP_ROOT_OBJ = None
    TEST_TEMP_ROOT = Path(os.environ["_FORENSICS_PYTEST_TEMP_ROOT"]).resolve()
else:
    _TEMP_ROOT_OBJ = tempfile.TemporaryDirectory(prefix="forensics_pytest_")
    TEST_TEMP_ROOT = Path(_TEMP_ROOT_OBJ.name).resolve()
    os.environ["_FORENSICS_PYTEST_TEMP_ROOT"] = str(TEST_TEMP_ROOT)

TEST_DB_PATH = (TEST_TEMP_ROOT / "test_forensics.db").resolve()
TEST_DB_URL = f"sqlite:///{TEST_DB_PATH.as_posix()}"
TEST_UPLOADS_DIR = (TEST_TEMP_ROOT / "uploads").resolve()
TEST_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def assert_strict_test_isolation(
    engine_obj=None,
    session_factory=None,
    upload_dir_value=_UNSET,
) -> None:
    """Hard safety guard: abort immediately if DB or upload paths resolve to real project storage."""
    import app.core as core_pkg
    from app.core import config as core_config
    from app.core import database as core_database

    eff_engine = engine_obj or core_database.engine
    eff_session_factory = session_factory or core_database.SessionLocal

    if engine_obj is None:
        if core_pkg.engine is not core_database.engine:
            raise RuntimeError(
                "ISOLATION VIOLATION: app.core.engine diverged from app.core.database.engine."
            )
        if not core_config.settings.DATABASE_URL or not str(core_config.settings.DATABASE_URL).strip():
            raise RuntimeError(
                "ISOLATION VIOLATION: settings.DATABASE_URL is unset or blank."
            )

    raw_db_target = eff_engine.url.database
    if not raw_db_target or raw_db_target == ":memory:":
        raise RuntimeError(
            f"ISOLATION VIOLATION: pytest global engine must use temp file DB, got {raw_db_target!r}."
        )
    resolved_db = Path(raw_db_target).resolve()

    if resolved_db in {REAL_PROJECT_DB, REAL_BACKEND_DB}:
        raise RuntimeError(
            f"ISOLATION VIOLATION: pytest attempted to target real project database '{resolved_db}'."
        )
    if not resolved_db.is_relative_to(TEST_TEMP_ROOT):
        raise RuntimeError(
            f"ISOLATION VIOLATION: database '{resolved_db}' is outside isolated temp dir '{TEST_TEMP_ROOT}'."
        )

    bound_engine = eff_session_factory.kw.get("bind")
    if bound_engine is None or not bound_engine.url.database:
        raise RuntimeError("ISOLATION VIOLATION: SessionLocal has no file-backed test engine bound.")
    resolved_session_db = Path(bound_engine.url.database).resolve()
    if resolved_session_db in {REAL_PROJECT_DB, REAL_BACKEND_DB} or not resolved_session_db.is_relative_to(
        TEST_TEMP_ROOT
    ):
        raise RuntimeError(
            f"ISOLATION VIOLATION: SessionLocal bound to disallowed database '{resolved_session_db}'."
        )

    raw_upload = core_config.settings.UPLOAD_DIR if upload_dir_value is _UNSET else upload_dir_value
    if raw_upload is None or (isinstance(raw_upload, str) and not raw_upload.strip()):
        raise RuntimeError(
            f"ISOLATION VIOLATION: UPLOAD_DIR must be a non-empty temporary directory path, got {raw_upload!r}."
        )
    try:
        eff_upload = Path(raw_upload).resolve()
    except (TypeError, ValueError, OSError) as exc:
        raise RuntimeError(
            f"ISOLATION VIOLATION: Invalid UPLOAD_DIR {raw_upload!r}: {exc}"
        ) from exc

    if (
        eff_upload == REAL_UPLOADS_DIR
        or eff_upload.is_relative_to(REAL_UPLOADS_DIR)
        or eff_upload.is_relative_to(REAL_DATA_DIR)
        or eff_upload.is_relative_to(_PROJECT_ROOT.resolve())
    ):
        raise RuntimeError(
            f"ISOLATION VIOLATION: pytest attempted to target real project path '{eff_upload}'."
        )
    sys_temp_root = Path(tempfile.gettempdir()).resolve()
    if not (eff_upload.is_relative_to(TEST_TEMP_ROOT) or eff_upload.is_relative_to(sys_temp_root)):
        raise RuntimeError(
            f"ISOLATION VIOLATION: upload directory '{eff_upload}' is outside allowed temporary roots."
        )


def _isolated_get_db() -> Generator[Session, None, None]:
    """FastAPI get_db dependency override backed strictly by the isolated test SessionLocal."""
    from app.core import database as core_database

    assert_strict_test_isolation()
    db = core_database.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def pytest_configure(config) -> None:
    """Configure isolated DB and upload paths before test collection imports app.* modules."""
    os.environ["DATABASE_URL"] = TEST_DB_URL
    os.environ["UPLOAD_DIR"] = str(TEST_UPLOADS_DIR)

    from app.core import config as core_config
    from app.core import database as core_database
    from app.main import app

    core_config.settings.DATABASE_URL = TEST_DB_URL
    core_config.settings.UPLOAD_DIR = str(TEST_UPLOADS_DIR)
    core_database.configure_database(TEST_DB_URL)

    try:
        assert_strict_test_isolation()
    except Exception as exc:
        pytest.exit(str(exc), returncode=1)

    app.dependency_overrides[core_database.get_db] = _isolated_get_db


def pytest_unconfigure(config) -> None:
    """Dispose SQLite connections and clean up temporary test workspace at session end."""
    try:
        from app.core import database as core_database
        from app.main import app

        app.dependency_overrides.pop(core_database.get_db, None)
        core_database.engine.dispose()
    except Exception:
        pass
    os.environ.pop("_FORENSICS_PYTEST_TEMP_ROOT", None)
    if _TEMP_ROOT_OBJ is not None:
        try:
            _TEMP_ROOT_OBJ.cleanup()
        except Exception:
            pass


@pytest.fixture(scope="session", autouse=True)
def isolated_test_environment():
    """Initialize isolated schema once per test session and verify safety invariants."""
    from app.core import database as core_database
    from app.main import app

    try:
        assert_strict_test_isolation()
    except Exception as exc:
        pytest.exit(str(exc), returncode=1)

    core_database.init_db()
    app.dependency_overrides[core_database.get_db] = _isolated_get_db

    yield {
        "temp_root": TEST_TEMP_ROOT,
        "db_path": TEST_DB_PATH,
        "upload_dir": TEST_UPLOADS_DIR,
        "real_project_db": REAL_PROJECT_DB,
        "real_backend_db": REAL_BACKEND_DB,
        "real_uploads_dir": REAL_UPLOADS_DIR,
        "assert_guard": assert_strict_test_isolation,
        "engine": core_database.engine,
        "session_factory": core_database.SessionLocal,
    }


@pytest.fixture(autouse=True)
def enforce_isolation_guard_per_test():
    """Verify before and after every test that DB and upload targets remain strictly isolated."""
    assert_strict_test_isolation()
    yield
    assert_strict_test_isolation()


@pytest.fixture(scope="module")
def db_session() -> Generator[Session, None, None]:
    """Shared module-scoped database session bound strictly to the isolated temporary engine."""
    from app.core import database as core_database

    assert_strict_test_isolation()
    core_database.init_db()
    db = core_database.SessionLocal()
    try:
        yield db
    finally:
        db.close()
