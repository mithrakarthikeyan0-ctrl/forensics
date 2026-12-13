"""Pydantic schemas for CLIP image embeddings and visual/text-to-image similarity search."""

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


FORENSIC_VISUAL_SEARCH_DISCLAIMER = (
    "Forensic Disclaimer: Visual and cross-modal CLIP similarity scores measure geometric "
    "proximity in a pretrained vision-language embedding space and must not be interpreted "
    "as proof of authenticity, identity, event occurrence, or contradiction."
)


class ImageEmbeddingGenerateRequest(BaseModel):
    """Payload to generate a CLIP semantic image embedding for an image evidence item."""

    reprocess: bool = Field(
        default=False,
        description="If True, regenerates and replaces existing CLIP embedding for the pinned revision.",
    )
    model_name: Optional[str] = Field(
        default=None,
        description="Optional CLIP model identifier override. Defaults to openai/clip-vit-base-patch32.",
    )


class ImageEmbeddingGenerateResponse(BaseModel):
    """Response returned after generating a CLIP image embedding."""

    evidence_id: int
    chunk_index: int
    modality: str
    model_name: str
    model_version: str
    embedding_dimension: int
    status: str
    message: str


class ImageEmbeddingStatusResponse(BaseModel):
    """Status summary of CLIP image embedding for a specific evidence item."""

    evidence_id: int
    has_embedding: bool
    modality: str = "image"
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    embedding_dimension: Optional[int] = None
    processing_status: Optional[str] = None
    created_at: Optional[datetime] = None


class VisualSearchRequest(BaseModel):
    """Payload for case-isolated image-to-image visual similarity search."""

    evidence_id: int = Field(
        ...,
        description="Source image evidence ID to match visually against case images.",
    )
    case_id: int = Field(
        ...,
        description="Mandatory case ID enforcing strict forensic search isolation.",
    )
    top_k: int = Field(default=10, ge=1, le=100, description="Maximum number of ranked image matches.")
    min_score: Optional[float] = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        description="Optional minimum cosine similarity cutoff.",
    )
    include_self: bool = Field(
        default=False,
        description="Whether to include the source image itself in the ranked results.",
    )
    model_name: Optional[str] = Field(
        default=None,
        description="Optional CLIP model identifier. Defaults to openai/clip-vit-base-patch32.",
    )


class TextToImageSearchRequest(BaseModel):
    """Payload for case-isolated CLIP text-to-image semantic retrieval."""

    query: str = Field(
        ...,
        min_length=1,
        description="Natural-language visual search query encoded with CLIP's text encoder.",
    )
    case_id: int = Field(
        ...,
        description="Mandatory case ID enforcing strict forensic search isolation.",
    )
    top_k: int = Field(default=10, ge=1, le=100, description="Maximum number of ranked image matches.")
    min_score: Optional[float] = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        description="Optional minimum cosine similarity cutoff.",
    )
    model_name: Optional[str] = Field(
        default=None,
        description="Optional CLIP model identifier. Defaults to openai/clip-vit-base-patch32.",
    )

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Search query cannot be empty or whitespace-only.")
        return value.strip()


class ImageSearchResultItem(BaseModel):
    """Ranked image search hit returned from visual or text-to-image CLIP similarity search."""

    evidence_id: int
    original_filename: str
    case_id: int
    file_type: str
    modality: str
    similarity_score: float = Field(description="Cosine similarity in range [-1.0, 1.0].")
    model_name: str
    model_version: str


class ImageSearchResponse(BaseModel):
    """Full response wrapper for visual and text-to-image CLIP similarity search."""

    search_mode: str
    case_id: int
    query: Optional[str] = None
    source_evidence_id: Optional[int] = None
    total_matches: int
    model_name: str
    model_version: str
    results: List[ImageSearchResultItem]
    disclaimer: str = Field(default=FORENSIC_VISUAL_SEARCH_DISCLAIMER)
