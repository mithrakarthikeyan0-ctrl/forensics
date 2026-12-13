"""Verification tests for Milestone 2E.1.4 & 2E.1.4.1 mandatory pytest DB and upload isolation."""

from pathlib import Path
import sys
import pytest
from sqlalchemy import create_engine, inspect

import app.core as core_pkg
from app.core import config as core_config
from app.core import database as core_database
from app.core.database import SessionLocal, engine, get_db, init_db
from app.main import app


def test_global_imports_and_settings_target_temp_directory(isolated_test_environment):
    """Direct imports of engine, SessionLocal, settings, and FastAPI dependency overrides all use temp storage."""
    temp_root = isolated_test_environment["temp_root"]
    test_db_path = isolated_test_environment["db_path"]
    test_uploads_dir = isolated_test_environment["upload_dir"]
    real_project_db = isolated_test_environment["real_project_db"]
    real_backend_db = isolated_test_environment["real_backend_db"]
    real_uploads_dir = isolated_test_environment["real_uploads_dir"]

    assert Path(core_database.engine.url.database).resolve() == test_db_path
    assert Path(engine.url.database).resolve() == test_db_path
    bound = SessionLocal.kw["bind"]
    assert Path(bound.url.database).resolve() == test_db_path
    assert Path(core_config.settings.UPLOAD_DIR).resolve() == test_uploads_dir
    assert temp_root in test_db_path.parents
    assert test_db_path != real_project_db
    assert test_db_path != real_backend_db
    assert test_uploads_dir != real_uploads_dir

    # FastAPI get_db dependency override yields session connected strictly to isolated DB
    assert get_db in app.dependency_overrides
    override_gen = app.dependency_overrides[get_db]()
    sess = next(override_gen)
    try:
        assert Path(sess.bind.url.database).resolve() == test_db_path
    finally:
        override_gen.close()

    # Running init_db() operates cleanly on the isolated temp DB
    init_db()
    assert test_db_path.exists()


def test_hard_safety_guard_blocks_real_project_paths(isolated_test_environment):
    """Safety guard aborts with RuntimeError if DB or upload directory points to real project storage."""
    assert_guard = isolated_test_environment["assert_guard"]
    real_project_db = isolated_test_environment["real_project_db"]
    real_backend_db = isolated_test_environment["real_backend_db"]
    real_uploads_dir = isolated_test_environment["real_uploads_dir"]

    bad_root_engine = create_engine(
        f"sqlite:///{real_project_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
            assert_guard(engine_obj=bad_root_engine)
    finally:
        bad_root_engine.dispose()

    bad_backend_engine = create_engine(
        f"sqlite:///{real_backend_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
            assert_guard(engine_obj=bad_backend_engine)
    finally:
        bad_backend_engine.dispose()

    with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
        assert_guard(upload_dir_value=real_uploads_dir)


def test_app_core_engine_sync_no_duplicate_engine_and_stale_engine_blocked(isolated_test_environment):
    """Regression test (2E.1.4.1):
    - app.core.engine and app.core.database.engine remain identical and dynamically synchronized.
    - configure_database() reuses the existing engine when targeting the same SQLite DB URL.
    - Replaced stale engines are blocked from connecting, and init_db() targets the active engine.
    """
    temp_root = isolated_test_environment["temp_root"]
    test_db_path = isolated_test_environment["db_path"]
    real_project_db = isolated_test_environment["real_project_db"]
    assert_guard = isolated_test_environment["assert_guard"]

    # Dynamic PEP 562 access in app.core always resolves to app.core.database.engine
    assert core_pkg.engine is core_database.engine
    assert core_pkg.SessionLocal is core_database.SessionLocal

    # Reconfiguring with the same DB URL must reuse the existing engine (no duplicate Engine #2)
    same_url = f"sqlite:///{test_db_path.as_posix()}"
    assert core_database.configure_database(same_url) is core_database.engine

    # A stale/replaced engine must fail closed on connect, while app.core.engine tracks the replacement
    saved_engine = core_database.engine
    dummy_stale_path = temp_root / "dummy_stale_initial.db"
    alt_db_path = temp_root / "alt_reconfigured.db"
    dummy_engine = core_database.create_configured_engine(f"sqlite:///{dummy_stale_path.as_posix()}")
    new_engine = None
    try:
        core_database.engine = dummy_engine
        assert core_pkg.engine is dummy_engine

        new_engine = core_database.configure_database(f"sqlite:///{alt_db_path.as_posix()}")
        assert new_engine is not dummy_engine
        assert core_database.engine is new_engine
        assert core_pkg.engine is new_engine

        # Old replaced engine cannot connect or write to any database
        with pytest.raises(RuntimeError, match="stale/replaced SQLAlchemy Engine"):
            dummy_engine.connect()

        # init_db() uses the newly configured engine, not a stale reference
        init_db()
        assert alt_db_path.exists()
        assert "cases" in inspect(new_engine).get_table_names()

        # Real project DB remains blocked by isolation guard
        real_engine = create_engine(
            f"sqlite:///{real_project_db.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        try:
            with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
                assert_guard(engine_obj=real_engine)
        finally:
            real_engine.dispose()
    finally:
        core_database.engine = saved_engine
        core_database.SessionLocal.configure(bind=saved_engine)
        assert core_pkg.engine is saved_engine
        if new_engine is not None and new_engine is not saved_engine:
            new_engine.dispose()
        dummy_engine.dispose()


def test_hard_safety_guard_rejects_invalid_and_escaped_upload_paths(isolated_test_environment, monkeypatch):
    """Regression test (2E.1.4.1): UPLOAD_DIR=None, blank, relative, root, data-dir, or escaped symlinks/junctions fail closed."""
    assert_guard = isolated_test_environment["assert_guard"]
    temp_root = isolated_test_environment["temp_root"]
    real_uploads_dir = isolated_test_environment["real_uploads_dir"]
    project_root = isolated_test_environment["real_project_db"].parent
    real_data_dir = real_uploads_dir.parent

    for invalid_value in (None, "", "   ", "\t\n", "data/uploads", project_root, real_data_dir, real_uploads_dir):
        with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
            assert_guard(upload_dir_value=invalid_value)

    # An unapproved path outside approved temporary and project roots must fail closed
    outside_allowed_roots_dir = project_root.parent / "unapproved_upload_dir_test"
    with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
        assert_guard(upload_dir_value=outside_allowed_roots_dir)

    # A symlink or Windows junction inside TEST_TEMP_ROOT pointing to real uploads must fail closed
    link_path = temp_root / "escaped_uploads_link"
    created_link = False
    try:
        try:
            link_path.symlink_to(real_uploads_dir, target_is_directory=True)
            created_link = True
        except OSError:
            if sys.platform == "win32" and real_uploads_dir.exists():
                try:
                    import _winapi
                    _winapi.CreateJunction(str(real_uploads_dir), str(link_path))
                    created_link = True
                except OSError:
                    created_link = False

        if not created_link:
            orig_resolve = Path.resolve

            def _fake_resolve(self, strict=False):
                if self == link_path:
                    return real_uploads_dir.resolve()
                return orig_resolve(self, strict=strict)

            monkeypatch.setattr(Path, "resolve", _fake_resolve)

        with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
            assert_guard(upload_dir_value=link_path)
    finally:
        if created_link and link_path.exists():
            link_path.rmdir()


def test_app_core_isolated_mode_blocks_real_project_paths(isolated_test_environment, monkeypatch):
    """Release audit guard: ENVIRONMENT=demo/testing fails closed against real forensics.db or data/uploads."""
    real_project_db = isolated_test_environment["real_project_db"]
    real_uploads_dir = isolated_test_environment["real_uploads_dir"]

    monkeypatch.setenv("ENVIRONMENT", "demo")
    monkeypatch.setenv("FORENSICS_REQUIRE_ISOLATED_DB", "1")
    monkeypatch.setattr(core_config.settings, "ENVIRONMENT", "demo")

    with pytest.raises(ValueError, match="non-empty"):
        core_database.create_configured_engine("   ")

    with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
        core_database.create_configured_engine(f"sqlite:///{real_project_db.as_posix()}")

    with pytest.raises(RuntimeError, match="ISOLATION VIOLATION"):
        core_database.assert_isolated_environment_safety(
            database_url=f"sqlite:///{(isolated_test_environment['temp_root'] / 'ok.db').as_posix()}",
            upload_dir=str(real_uploads_dir),
        )

