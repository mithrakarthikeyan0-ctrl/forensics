"""Pydantic schemas for semantic embeddings and vector similarity search."""

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class EmbeddingGenerateRequest(BaseModel):
    """Payload to trigger semantic embedding generation for evidence chunks."""

    reprocess: bool = Field(
        default=False,
        description="If True, re-generates and overwrites previous embeddings for the specified model.",
    )
    model_name: Optional[str] = Field(
        default=None,
        description="Optional model identifier override. Defaults to sentence-transformers/all-MiniLM-L6-v2.",
    )


class EmbeddingGenerateResponse(BaseModel):
    """Response returned upon generating embeddings for an evidence item."""

    evidence_id: int
    total_chunks: int
    embedded_chunks: int
    model_name: str
    model_version: str
    embedding_dimension: int
    status: str
    message: str


class EmbeddingStatusResponse(BaseModel):
    """Status summary of embeddings for a specific evidence item."""

    evidence_id: int
    has_embeddings: bool
    total_embeddings: int
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    embedding_dimension: Optional[int] = None
    created_at: Optional[datetime] = None


class EmbeddingItemResponse(BaseModel):
    """Granular embedding metadata for a single evidence chunk."""

    id: int
    evidence_id: int
    chunk_index: int
    modality: str
    model_name: str
    model_version: str
    embedding_dimension: int
    chunk_text: Optional[str] = None
    processing_status: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class EmbeddingSearchRequest(BaseModel):
    """Payload for text-to-evidence semantic vector similarity search."""

    query: str = Field(..., min_length=1, description="Natural language forensic search query.")
    case_id: int = Field(
        ...,
        description="Mandatory case ID scoping semantic search strictly to a single investigation case.",
    )
    evidence_id: Optional[int] = Field(default=None, description="Optional filter scoping search to a single evidence item.")
    top_k: int = Field(default=10, ge=1, le=100, description="Maximum number of ranked matching chunks to return.")
    min_score: Optional[float] = Field(default=None, ge=-1.0, le=1.0, description="Optional minimum cosine similarity cutoff.")
    model_name: Optional[str] = Field(default=None, description="Model namespace to search. Defaults to all-MiniLM-L6-v2.")


class EmbeddingSearchResultItem(BaseModel):
    """Ranked search result item returned from cosine similarity vector search."""

    evidence_id: int
    original_filename: str
    case_id: int
    chunk_index: int
    chunk_text: str
    similarity_score: float = Field(description="Cosine similarity in range [-1.0, 1.0].")
    model_name: str
    model_version: str


class EmbeddingSearchResponse(BaseModel):
    """Full response wrapper for vector similarity search results."""

    query: str
    total_matches: int
    model_name: str
    model_version: str
    results: List[EmbeddingSearchResultItem]
    disclaimer: str = Field(
        default=(
            "Forensic Disclaimer: Semantic similarity scores reflect geometric proximity in "
            "embedding space and must not be interpreted as definitive proof of authenticity, "
            "veracity, or contradiction in judicial proceedings."
        )
    )
