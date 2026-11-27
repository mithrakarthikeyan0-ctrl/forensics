"""Application configuration settings using Pydantic Settings."""

import os
from typing import List, Union
from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Core application settings loaded from environment variables or defaults."""

    # Project Information
    PROJECT_NAME: str = "Provenance-Aware Multimodal Forensic Intelligence Framework"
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

    # File Storage Paths (relative to backend folder)
    UPLOAD_DIR: str = "../data/uploads"
    DATASETS_DIR: str = "../data/datasets"
    TRAINED_MODELS_DIR: str = "../trained_models"
    MODELS_DIR: str = "../trained_models"

    # Ingestion & Security Limits (100MB default limit)
    MAX_FILE_SIZE_BYTES: int = 100 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
