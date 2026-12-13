"""Application configuration settings using Pydantic Settings."""

import os
from pathlib import Path
from typing import List, Union
from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_CORE_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _CORE_DIR.parent.parent
_PROJECT_ROOT = _BACKEND_DIR.parent


class Settings(BaseSettings):
    """Core application settings loaded from environment variables or defaults."""

    # Project Information
    PROJECT_NAME: str = "CrossCheck — Provenance-Aware Multimodal Forensic Intelligence Framework"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"

    # Database Configuration (Defaults to SQLite in backend root)
    DATABASE_URL: str = "sqlite:///./forensics.db"

    # CORS Configuration
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    # File Storage Paths (anchored to project root)
    UPLOAD_DIR: str = str(_PROJECT_ROOT / "data" / "uploads")
    DATASETS_DIR: str = str(_PROJECT_ROOT / "data" / "datasets")
    TRAINED_MODELS_DIR: str = str(_PROJECT_ROOT / "models")
    MODELS_DIR: str = str(_PROJECT_ROOT / "models")

    # Ingestion & Security Limits (100MB default limit)
    MAX_FILE_SIZE_BYTES: int = 100 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
