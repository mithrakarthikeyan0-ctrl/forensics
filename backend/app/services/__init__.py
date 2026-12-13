"""Services module exports."""

from app.services.file_validator import (
    ValidationError,
    validate_file_metadata,
    sanitize_filename,
    generate_stored_filename,
)
from app.services.hasher import calculate_sha256, verify_file_hash
from app.services.metadata_extractor import extract_metadata
from app.services.ingestion import ingest_evidence_file, get_case_upload_dir
from app.services.feature_extraction import run_feature_extraction, get_extracted_features
from app.services.embedding_service import (
    TextEmbeddingService,
    compute_cosine_similarity,
    DEFAULT_MODEL_NAME,
    DEFAULT_EMBEDDING_DIM,
)
from app.services.embedding_pipeline import (
    generate_evidence_embeddings,
    get_evidence_embeddings_status,
    get_evidence_embeddings_list,
    search_evidence_embeddings,
)
from app.services.image_embedding_service import (
    ImageEmbeddingService,
    DEFAULT_CLIP_MODEL_NAME,
    DEFAULT_CLIP_MODEL_REVISION,
    DEFAULT_CLIP_EMBEDDING_DIM,
)
from app.services.image_embedding_pipeline import (
    generate_image_embedding,
    get_image_embedding_status,
    search_images_by_image,
    search_images_by_text,
)
from app.services.temporal import (
    AnchorPoint,
    ClockModelResult,
    ParsedTemporalResult,
    parse_and_normalize_timestamp,
    estimate_clock_model,
    extract_evidence_temporal_observations,
    extract_case_temporal_observations,
    align_case_temporal_observations,
)
from app.services.claim_extractor import (
    CLAIM_EXTRACTOR_VERSION,
    create_manual_claim,
    extract_case_claims,
    extract_evidence_claims,
    verify_claim,
)

__all__ = [
    "ValidationError",
    "validate_file_metadata",
    "sanitize_filename",
    "generate_stored_filename",
    "calculate_sha256",
    "verify_file_hash",
    "extract_metadata",
    "ingest_evidence_file",
    "get_case_upload_dir",
    "run_feature_extraction",
    "get_extracted_features",
    "TextEmbeddingService",
    "compute_cosine_similarity",
    "DEFAULT_MODEL_NAME",
    "DEFAULT_EMBEDDING_DIM",
    "generate_evidence_embeddings",
    "get_evidence_embeddings_status",
    "get_evidence_embeddings_list",
    "search_evidence_embeddings",
    "ImageEmbeddingService",
    "DEFAULT_CLIP_MODEL_NAME",
    "DEFAULT_CLIP_MODEL_REVISION",
    "DEFAULT_CLIP_EMBEDDING_DIM",
    "generate_image_embedding",
    "get_image_embedding_status",
    "search_images_by_image",
    "search_images_by_text",
    "AnchorPoint",
    "ClockModelResult",
    "ParsedTemporalResult",
    "parse_and_normalize_timestamp",
    "estimate_clock_model",
    "extract_evidence_temporal_observations",
    "extract_case_temporal_observations",
    "align_case_temporal_observations",
    "CLAIM_EXTRACTOR_VERSION",
    "create_manual_claim",
    "extract_case_claims",
    "extract_evidence_claims",
    "verify_claim",
]
