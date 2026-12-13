"""Core module exports for settings and database."""

from app.core.config import settings
from app.core.database import Base, get_db, init_db

__all__ = ["settings", "Base", "engine", "SessionLocal", "get_db", "init_db"]


def __getattr__(name: str):
    """Resolve mutable database bindings dynamically so re-exports never go stale."""
    if name == "engine":
        from app.core import database

        return database.engine
    if name == "SessionLocal":
        from app.core import database

        return database.SessionLocal
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
