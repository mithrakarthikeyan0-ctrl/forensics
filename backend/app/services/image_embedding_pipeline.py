"""Pipeline service orchestrating CLIP image embedding generation and visual/cross-modal search."""

import logging
from typing import Any, Dict, List, Optional
import numpy as np
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.evidence import Evidence
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.processing_log import ProcessingLog
from app.schemas.image_embedding import FORENSIC_VISUAL_SEARCH_DISCLAIMER
from app.services.feature_extraction import get_evidence_file_path
from app.services.image_embedding_service import (
    DEFAULT_CLIP_MODEL_NAME,
    ImageEmbeddingService,
    compute_cosine_similarity,
)

logger = logging.getLogger(__name__)

# Single-image evidence items consistently map to chunk_index = 0
IMAGE_EMBEDDING_CHUNK_INDEX = 0
IMAGE_MODALITY = "image"


def _validate_case_exists(db: Session, case_id: int) -> Case:
    """Enforce mandatory non-null integer case_id and verify case presence in DB."""
    if case_id is None or isinstance(case_id, bool) or not isinstance(case_id, int):
        raise ValueError("A valid integer case_id is mandatory for visual forensic search.")

    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")
    return case


def generate_image_embedding(
    db: Session,
    evidence_id: int,
    reprocess: bool = False,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate and persist a 512-dim float32 CLIP embedding for an image evidence asset.

    Never mutates or overwrites original evidence files on disk.
    """
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise LookupError(f"Evidence with ID {evidence_id} not found.")

    if (evidence.file_type or "").upper() != "IMAGE":
        raise ValueError(
            f"Evidence {evidence_id} has file_type '{evidence.file_type}', expected IMAGE."
        )

    target_model = model_name or DEFAULT_CLIP_MODEL_NAME
    service = ImageEmbeddingService.get_instance(model_name=target_model)
    target_version = service.model_revision

    existing_record = (
        db.query(EvidenceEmbedding)
        .filter(
            EvidenceEmbedding.evidence_id == evidence_id,
            EvidenceEmbedding.chunk_index == IMAGE_EMBEDDING_CHUNK_INDEX,
            EvidenceEmbedding.modality == IMAGE_MODALITY,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
        )
        .first()
    )

    if existing_record and existing_record.processing_status == "completed" and not reprocess:
        return {
            "evidence_id": evidence.id,
            "chunk_index": IMAGE_EMBEDDING_CHUNK_INDEX,
            "modality": IMAGE_MODALITY,
            "model_name": target_model,
            "model_version": target_version,
            "embedding_dimension": existing_record.embedding_dimension,
            "status": "completed",
            "message": (
                f"Evidence already has an image embedding for model '{target_model}' "
                f"(rev: {target_version}). Pass reprocess=True to regenerate."
            ),
        }

    file_path = get_evidence_file_path(evidence)
    if not file_path.exists():
        error_msg = f"Image evidence file not found on disk at {file_path}"
        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="image_embedding_generation",
                status="error",
                message=error_msg,
            )
        )
        db.commit()
        raise FileNotFoundError(error_msg)

    try:
        vectors = service.encode_images([file_path], batch_size=1, normalize=True)
        vec = vectors[0]
    except ValueError as e:
        error_msg = f"Image validation failed during CLIP embedding: {e}"
        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="image_embedding_generation",
                status="error",
                message=error_msg,
            )
        )
        db.commit()
        raise ValueError(error_msg) from e
    except RuntimeError as e:
        error_msg = f"CLIP model inference failed: {e}"
        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="image_embedding_generation",
                status="error",
                message=error_msg,
            )
        )
        db.commit()
        raise

    if existing_record and reprocess:
        db.delete(existing_record)
        db.flush()

    emb_record = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=IMAGE_EMBEDDING_CHUNK_INDEX,
        modality=IMAGE_MODALITY,
        model_name=target_model,
        model_version=target_version,
        embedding_dimension=int(vec.shape[0]),
        chunk_text=None,
        processing_status="completed",
    )
    emb_record.set_vector(vec)
    db.add(emb_record)

    db.add(
        ProcessingLog(
            evidence_id=evidence.id,
            processing_stage="image_embedding_generation",
            status="success",
            message=(
                f"Generated CLIP image embedding ({emb_record.embedding_dimension}-dim) "
                f"using model '{target_model}' (rev: {target_version})."
            ),
        )
    )
    db.commit()

    return {
        "evidence_id": evidence.id,
        "chunk_index": IMAGE_EMBEDDING_CHUNK_INDEX,
        "modality": IMAGE_MODALITY,
        "model_name": target_model,
        "model_version": target_version,
        "embedding_dimension": emb_record.embedding_dimension,
        "status": "completed",
        "message": f"Successfully generated {emb_record.embedding_dimension}-dim CLIP image embedding.",
    }


def get_image_embedding_status(
    db: Session,
    evidence_id: int,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieve CLIP image embedding generation status for an evidence item."""
    query = db.query(EvidenceEmbedding).filter(
        EvidenceEmbedding.evidence_id == evidence_id,
        EvidenceEmbedding.modality == IMAGE_MODALITY,
    )
    if model_name:
        query = query.filter(EvidenceEmbedding.model_name == model_name)

    record = query.order_by(EvidenceEmbedding.created_at.desc()).first()

    return {
        "evidence_id": evidence_id,
        "has_embedding": record is not None and record.processing_status == "completed",
        "modality": IMAGE_MODALITY,
        "model_name": record.model_name if record else None,
        "model_version": record.model_version if record else None,
        "embedding_dimension": record.embedding_dimension if record else None,
        "processing_status": record.processing_status if record else "pending",
        "created_at": record.created_at if record else None,
    }


def _rank_image_candidates(
    query_vec: np.ndarray,
    candidates: List[Any],
    expected_dim: int,
    expected_case_id: int,
    top_k: int,
    min_score: Optional[float],
) -> List[Dict[str, Any]]:
    """Compute cosine similarity over candidate CLIP image vectors with case-isolation check."""
    doc_vectors_list = []
    metadata_list = []

    for emb, ev in candidates:
        if ev.case_id != expected_case_id:
            raise RuntimeError(
                f"Case isolation violation detected: expected case_id={expected_case_id}, got {ev.case_id}."
            )
        vec = emb.vector
        if vec.shape[0] == expected_dim:
            doc_vectors_list.append(vec)
            metadata_list.append((emb, ev))

    if not doc_vectors_list:
        return []

    doc_matrix = np.vstack(doc_vectors_list)
    scores = compute_cosine_similarity(query_vec, doc_matrix)
    ranked_indices = np.argsort(-scores)

    results: List[Dict[str, Any]] = []
    for idx in ranked_indices:
        score = float(scores[idx])
        if min_score is not None and score < min_score:
            continue

        emb, ev = metadata_list[idx]
        if ev.case_id != expected_case_id:
            raise RuntimeError(
                f"Case isolation violation detected: expected case_id={expected_case_id}, got {ev.case_id}."
            )
        results.append(
            {
                "evidence_id": ev.id,
                "original_filename": ev.original_filename,
                "case_id": ev.case_id,
                "file_type": ev.file_type,
                "modality": emb.modality,
                "similarity_score": round(score, 4),
                "model_name": emb.model_name,
                "model_version": emb.model_version,
            }
        )
        if len(results) >= top_k:
            break

    return results


def search_images_by_image(
    db: Session,
    evidence_id: int,
    case_id: int,
    top_k: int = 10,
    min_score: Optional[float] = None,
    include_self: bool = False,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute case-isolated image-to-image visual similarity search using CLIP vectors."""
    _validate_case_exists(db, case_id)

    target_model = model_name or DEFAULT_CLIP_MODEL_NAME
    service = ImageEmbeddingService.get_instance(model_name=target_model)
    target_version = service.model_revision

    source_ev = (
        db.query(Evidence)
        .filter(Evidence.id == evidence_id, Evidence.case_id == case_id)
        .first()
    )
    if not source_ev:
        raise LookupError(f"Image evidence ID {evidence_id} not found in Case ID {case_id}.")

    if (source_ev.file_type or "").upper() != "IMAGE":
        raise ValueError(
            f"Source evidence {evidence_id} has file_type '{source_ev.file_type}', expected IMAGE."
        )

    source_emb = (
        db.query(EvidenceEmbedding)
        .filter(
            EvidenceEmbedding.evidence_id == evidence_id,
            EvidenceEmbedding.chunk_index == IMAGE_EMBEDDING_CHUNK_INDEX,
            EvidenceEmbedding.modality == IMAGE_MODALITY,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
            EvidenceEmbedding.processing_status == "completed",
        )
        .first()
    )
    if not source_emb:
        raise ValueError(
            f"Image evidence {evidence_id} does not have a CLIP embedding for model "
            f"'{target_model}' (rev: {target_version}). Generate image embeddings first."
        )

    source_vec = source_emb.vector
    if source_vec.shape[0] != service.dimension:
        raise ValueError(
            f"Stored embedding dimension mismatch ({source_vec.shape[0]} vs {service.dimension})."
        )

    q_db = (
        db.query(EvidenceEmbedding, Evidence)
        .join(Evidence, EvidenceEmbedding.evidence_id == Evidence.id)
        .filter(
            Evidence.case_id == case_id,
            EvidenceEmbedding.modality == IMAGE_MODALITY,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
            EvidenceEmbedding.processing_status == "completed",
        )
    )
    if not include_self:
        q_db = q_db.filter(EvidenceEmbedding.evidence_id != evidence_id)

    candidates = q_db.all()
    results = _rank_image_candidates(
        query_vec=source_vec,
        candidates=candidates,
        expected_dim=service.dimension,
        expected_case_id=case_id,
        top_k=top_k,
        min_score=min_score,
    )

    return {
        "search_mode": "visual",
        "case_id": case_id,
        "query": None,
        "source_evidence_id": evidence_id,
        "total_matches": len(results),
        "model_name": target_model,
        "model_version": target_version,
        "results": results,
        "disclaimer": FORENSIC_VISUAL_SEARCH_DISCLAIMER,
    }


def search_images_by_text(
    db: Session,
    query: str,
    case_id: int,
    top_k: int = 10,
    min_score: Optional[float] = None,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute case-isolated CLIP text-to-image semantic retrieval."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty or whitespace-only.")
    clean_query = query.strip()

    _validate_case_exists(db, case_id)

    target_model = model_name or DEFAULT_CLIP_MODEL_NAME
    service = ImageEmbeddingService.get_instance(model_name=target_model)
    target_version = service.model_revision

    candidates = (
        db.query(EvidenceEmbedding, Evidence)
        .join(Evidence, EvidenceEmbedding.evidence_id == Evidence.id)
        .filter(
            Evidence.case_id == case_id,
            EvidenceEmbedding.modality == IMAGE_MODALITY,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
            EvidenceEmbedding.processing_status == "completed",
        )
        .all()
    )

    if not candidates:
        return {
            "search_mode": "text_to_image",
            "case_id": case_id,
            "query": clean_query,
            "source_evidence_id": None,
            "total_matches": 0,
            "model_name": target_model,
            "model_version": target_version,
            "results": [],
            "disclaimer": FORENSIC_VISUAL_SEARCH_DISCLAIMER,
        }

    # Encode query using CLIP's text encoder (never MiniLM) for the exact same revision
    query_vec = service.encode_texts([clean_query], normalize=True)[0]

    results = _rank_image_candidates(
        query_vec=query_vec,
        candidates=candidates,
        expected_dim=service.dimension,
        expected_case_id=case_id,
        top_k=top_k,
        min_score=min_score,
    )

    return {
        "search_mode": "text_to_image",
        "case_id": case_id,
        "query": clean_query,
        "source_evidence_id": None,
        "total_matches": len(results),
        "model_name": target_model,
        "model_version": target_version,
        "results": results,
        "disclaimer": FORENSIC_VISUAL_SEARCH_DISCLAIMER,
    }
