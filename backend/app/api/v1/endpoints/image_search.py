"""API endpoints for CLIP image embedding generation and visual/text-to-image search."""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.schemas.image_embedding import (
    ImageEmbeddingGenerateRequest,
    ImageEmbeddingGenerateResponse,
    ImageEmbeddingStatusResponse,
    ImageSearchResponse,
    TextToImageSearchRequest,
    VisualSearchRequest,
)
from app.services.image_embedding_pipeline import (
    generate_image_embedding,
    get_image_embedding_status,
    search_images_by_image,
    search_images_by_text,
)

router = APIRouter()


@router.post(
    "/evidence/{evidence_id}/image-embeddings/generate",
    response_model=ImageEmbeddingGenerateResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate CLIP Image Embedding for Image Evidence",
)
def generate_image_embedding_endpoint(
    evidence_id: int,
    payload: ImageEmbeddingGenerateRequest = ImageEmbeddingGenerateRequest(),
    db: Session = Depends(get_db),
) -> ImageEmbeddingGenerateResponse:
    """Generate a 512-dimensional L2-normalized CLIP embedding for an image evidence item."""
    try:
        result = generate_image_embedding(
            db=db,
            evidence_id=evidence_id,
            reprocess=payload.reprocess,
            model_name=payload.model_name,
        )
        return ImageEmbeddingGenerateResponse(**result)
    except (LookupError, FileNotFoundError) as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"CLIP image embedding error: {str(e)}",
        )


@router.get(
    "/evidence/{evidence_id}/image-embeddings/status",
    response_model=ImageEmbeddingStatusResponse,
    summary="Get CLIP Image Embedding Status",
)
def get_image_embedding_status_endpoint(
    evidence_id: int,
    model_name: Optional[str] = None,
    db: Session = Depends(get_db),
) -> ImageEmbeddingStatusResponse:
    """Retrieve CLIP image embedding status and revision metadata for an evidence asset."""
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence with ID {evidence_id} not found.",
        )

    status_data = get_image_embedding_status(
        db=db,
        evidence_id=evidence_id,
        model_name=model_name,
    )
    return ImageEmbeddingStatusResponse(**status_data)


@router.post(
    "/image-search/visual",
    response_model=ImageSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Image-to-Image Visual Similarity Search",
)
def search_visual_similarity_endpoint(
    payload: VisualSearchRequest,
    db: Session = Depends(get_db),
) -> ImageSearchResponse:
    """Retrieve visually similar images within the same investigation case using CLIP embeddings."""
    case = db.query(Case).filter(Case.id == payload.case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {payload.case_id} not found.",
        )

    try:
        result = search_images_by_image(
            db=db,
            evidence_id=payload.evidence_id,
            case_id=payload.case_id,
            top_k=payload.top_k,
            min_score=payload.min_score,
            include_self=payload.include_self,
            model_name=payload.model_name,
        )
        return ImageSearchResponse(**result)
    except LookupError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Visual similarity search error: {str(e)}",
        )


@router.post(
    "/image-search/text",
    response_model=ImageSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Text-to-Image CLIP Semantic Search",
)
def search_text_to_image_endpoint(
    payload: TextToImageSearchRequest,
    db: Session = Depends(get_db),
) -> ImageSearchResponse:
    """Retrieve case images matching a natural-language query using CLIP's text encoder."""
    case = db.query(Case).filter(Case.id == payload.case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {payload.case_id} not found.",
        )

    try:
        result = search_images_by_text(
            db=db,
            query=payload.query,
            case_id=payload.case_id,
            top_k=payload.top_k,
            min_score=payload.min_score,
            model_name=payload.model_name,
        )
        return ImageSearchResponse(**result)
    except LookupError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Text-to-image search error: {str(e)}",
        )
