"""Pipeline service orchestrating evidence chunk embedding generation and semantic search."""

import logging
from typing import Any, Dict, List, Optional
import numpy as np
from sqlalchemy.orm import Session
from sqlalchemy import delete

from app.models.case import Case
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.processing_log import ProcessingLog
from app.services.embedding_service import (
    DEFAULT_MODEL_NAME,
    DEFAULT_MODEL_REVISION,
    DEFAULT_EMBEDDING_DIM,
    TextEmbeddingService,
    compute_cosine_similarity,
)

logger = logging.getLogger(__name__)


def generate_evidence_embeddings(
    db: Session,
    evidence_id: int,
    reprocess: bool = False,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate dense semantic vector embeddings for an evidence item's extracted text chunks.

    Args:
        db: Active SQLAlchemy database session.
        evidence_id: Primary key of the evidence item.
        reprocess: If True, regenerates and overwrites previous embeddings for the model.
        model_name: Optional model identifier override.

    Returns:
        Summary dict containing generation status, counts, and model metadata.

    Raises:
        ValueError: If evidence does not exist, has not been extracted, or lacks readable chunks.
    """
    target_model = model_name or DEFAULT_MODEL_NAME
    service = TextEmbeddingService.get_instance(model_name=target_model)
    target_version = service.model_revision

    # 1. Verify Evidence exists
    evidence = db.query(Evidence).filter(Evidence.id == evidence_id).first()
    if not evidence:
        raise ValueError(f"Evidence item with ID {evidence_id} not found.")

    # 2. Verify ExtractedFeature exists and is not failed
    feature_record = (
        db.query(ExtractedFeature)
        .filter(ExtractedFeature.evidence_id == evidence_id)
        .first()
    )
    if not feature_record:
        raise ValueError(
            f"Evidence item {evidence_id} has not undergone feature extraction yet. "
            f"Trigger feature extraction before generating embeddings."
        )

    if feature_record.extraction_status == "failed":
        raise ValueError(
            f"Cannot generate embeddings: feature extraction for evidence {evidence_id} failed."
        )

    # 3. Extract embedding chunks from feature payload
    features_data = feature_record.extracted_features or {}
    chunks = features_data.get("embedding_chunks", [])

    # If no pre-chunked segments exist, attempt fallback to full_text if available
    if not chunks:
        full_text = features_data.get("full_text", "")
        if full_text and full_text.strip():
            chunks = [{
                "chunk_index": 0,
                "text": full_text.strip()[:1000],
                "char_start": 0,
                "char_end": len(full_text.strip()[:1000]),
                "word_count": len(full_text.strip()[:1000].split()),
            }]

    if not chunks:
        # Record skipped log
        log_entry = ProcessingLog(
            evidence_id=evidence.id,
            processing_stage="embedding_generation",
            status="skipped",
            message=f"No text chunks found for embedding generation in evidence {evidence.original_filename}.",
        )
        db.add(log_entry)
        db.commit()

        return {
            "evidence_id": evidence.id,
            "total_chunks": 0,
            "embedded_chunks": 0,
            "model_name": target_model,
            "model_version": target_version,
            "embedding_dimension": service.dimension,
            "status": "completed",
            "message": "No text content available to embed for this evidence asset.",
        }

    # 4. Check for existing embeddings for this evidence and model
    existing_count = (
        db.query(EvidenceEmbedding)
        .filter(
            EvidenceEmbedding.evidence_id == evidence_id,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
        )
        .count()
    )

    if existing_count > 0 and not reprocess:
        return {
            "evidence_id": evidence.id,
            "total_chunks": len(chunks),
            "embedded_chunks": existing_count,
            "model_name": target_model,
            "model_version": target_version,
            "embedding_dimension": service.dimension,
            "status": "completed",
            "message": (
                f"Evidence already has {existing_count} embeddings for model '{target_model}'. "
                f"Pass reprocess=True to regenerate."
            ),
        }

    # If reprocessing, safely purge previous embeddings for this model
    if existing_count > 0 and reprocess:
        db.query(EvidenceEmbedding).filter(
            EvidenceEmbedding.evidence_id == evidence_id,
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
        ).delete(synchronize_session="fetch")
        db.flush()

    # 5. Extract chunk texts and encode them in batches
    texts_to_encode = [c.get("text", "").strip() for c in chunks]
    vectors = service.encode_texts(texts_to_encode, batch_size=16, normalize=True)

    # 6. Persist vector records
    new_embeddings = []
    for idx, (chunk_dict, vec) in enumerate(zip(chunks, vectors)):
        chunk_idx = chunk_dict.get("chunk_index", idx)
        chunk_text = chunk_dict.get("text", "")

        emb_record = EvidenceEmbedding(
            evidence_id=evidence.id,
            chunk_index=chunk_idx,
            modality=feature_record.modality or "document",
            model_name=target_model,
            model_version=target_version,
            embedding_dimension=int(vec.shape[0]),
            chunk_text=chunk_text,
            processing_status="completed",
        )
        emb_record.set_vector(vec)
        new_embeddings.append(emb_record)

    db.add_all(new_embeddings)

    # 7. Record audit trail in ProcessingLog
    log_entry = ProcessingLog(
        evidence_id=evidence.id,
        processing_stage="embedding_generation",
        status="success",
        message=(
            f"Generated {len(new_embeddings)} semantic embeddings ({service.dimension}-dim) "
            f"using model '{target_model}' (rev: {target_version})."
        ),
    )
    db.add(log_entry)
    db.commit()

    return {
        "evidence_id": evidence.id,
        "total_chunks": len(chunks),
        "embedded_chunks": len(new_embeddings),
        "model_name": target_model,
        "model_version": target_version,
        "embedding_dimension": service.dimension,
        "status": "completed",
        "message": f"Successfully generated {len(new_embeddings)} embeddings.",
    }


def get_evidence_embeddings_status(
    db: Session,
    evidence_id: int,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Retrieve embedding generation status for a specific evidence item."""
    query = db.query(EvidenceEmbedding).filter(
        EvidenceEmbedding.evidence_id == evidence_id,
        EvidenceEmbedding.modality != "image",
    )
    if model_name:
        query = query.filter(EvidenceEmbedding.model_name == model_name)

    records = query.order_by(EvidenceEmbedding.chunk_index.asc()).all()
    count = len(records)

    first = records[0] if count > 0 else None

    return {
        "evidence_id": evidence_id,
        "has_embeddings": (count > 0),
        "total_embeddings": count,
        "model_name": first.model_name if first else None,
        "model_version": first.model_version if first else None,
        "embedding_dimension": first.embedding_dimension if first else None,
        "created_at": first.created_at if first else None,
    }


def get_evidence_embeddings_list(
    db: Session,
    evidence_id: int,
    model_name: Optional[str] = None,
) -> List[EvidenceEmbedding]:
    """Retrieve full list of embedding items for an evidence asset."""
    query = db.query(EvidenceEmbedding).filter(
        EvidenceEmbedding.evidence_id == evidence_id,
        EvidenceEmbedding.modality != "image",
    )
    if model_name:
        query = query.filter(EvidenceEmbedding.model_name == model_name)
    return query.order_by(EvidenceEmbedding.chunk_index.asc()).all()


def search_evidence_embeddings(
    db: Session,
    query: str,
    case_id: int,
    evidence_id: Optional[int] = None,
    top_k: int = 10,
    min_score: Optional[float] = None,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute text-to-evidence semantic vector similarity search using NumPy cosine similarity.

    Strictly isolated to a single existing investigation case (`case_id`).

    Args:
        db: Active SQLAlchemy database session.
        query: Query string to embed and match.
        case_id: Mandatory investigation case ID scoping the search.
        evidence_id: Optional filter scoping search to a single evidence asset within the case.
        top_k: Maximum number of ranked items to return.
        min_score: Minimum cosine similarity threshold.
        model_name: Target model namespace (defaults to all-MiniLM-L6-v2).

    Returns:
        Ranked list of matching chunk hits with similarity scores and forensic disclaimer.

    Raises:
        ValueError: If `case_id` is missing or invalid.
        LookupError: If the requested `case_id` does not exist.
    """
    if case_id is None or isinstance(case_id, bool) or not isinstance(case_id, int):
        raise ValueError("A valid integer case_id is mandatory for semantic search.")

    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    target_model = model_name or DEFAULT_MODEL_NAME
    service = TextEmbeddingService.get_instance(model_name=target_model)
    target_version = service.model_revision

    # Query candidate embedding rows, strictly scoped to the target case and exact model/revision
    q_db = (
        db.query(EvidenceEmbedding, Evidence)
        .join(Evidence, EvidenceEmbedding.evidence_id == Evidence.id)
        .filter(
            Evidence.case_id == case_id,
            EvidenceEmbedding.modality != "image",
            EvidenceEmbedding.model_name == target_model,
            EvidenceEmbedding.model_version == target_version,
            EvidenceEmbedding.processing_status == "completed",
        )
    )

    if evidence_id is not None:
        q_db = q_db.filter(EvidenceEmbedding.evidence_id == evidence_id)

    candidates = q_db.all()

    if not candidates:
        return {
            "query": query,
            "total_matches": 0,
            "model_name": target_model,
            "model_version": target_version,
            "results": [],
            "disclaimer": (
                "Forensic Disclaimer: Semantic similarity scores reflect geometric proximity in "
                "embedding space and must not be interpreted as definitive proof of authenticity, "
                "veracity, or contradiction in judicial proceedings."
            ),
        }

    # Encode query string into vector using the same model
    query_vec = service.encode_texts([query], normalize=True)[0]

    # Unpack document vectors from candidate rows
    doc_vectors_list = []
    metadata_list = []

    for emb, ev in candidates:
        v = emb.vector
        if v.shape[0] == service.dimension:
            doc_vectors_list.append(v)
            metadata_list.append((emb, ev))

    if not doc_vectors_list:
        return {
            "query": query,
            "total_matches": 0,
            "model_name": target_model,
            "model_version": target_version,
            "results": [],
            "disclaimer": (
                "Forensic Disclaimer: Semantic similarity scores reflect geometric proximity in "
                "embedding space and must not be interpreted as definitive proof of authenticity, "
                "veracity, or contradiction in judicial proceedings."
            ),
        }

    doc_matrix = np.vstack(doc_vectors_list)

    # Compute cosine similarity scores via NumPy
    scores = compute_cosine_similarity(query_vec, doc_matrix)

    # Rank results descending by similarity score
    ranked_indices = np.argsort(-scores)

    results: List[Dict[str, Any]] = []
    for idx in ranked_indices:
        score = float(scores[idx])
        if min_score is not None and score < min_score:
            continue

        emb, ev = metadata_list[idx]
        if ev.case_id != case_id:
            raise RuntimeError(
                f"Case isolation violation detected: expected case_id={case_id}, got {ev.case_id}."
            )
        results.append({
            "evidence_id": ev.id,
            "original_filename": ev.original_filename,
            "case_id": ev.case_id,
            "chunk_index": emb.chunk_index,
            "chunk_text": emb.chunk_text or "",
            "similarity_score": round(score, 4),
            "model_name": emb.model_name,
            "model_version": emb.model_version,
        })

        if len(results) >= top_k:
            break

    return {
        "query": query,
        "total_matches": len(results),
        "model_name": target_model,
        "model_version": target_version,
        "results": results,
        "disclaimer": (
            "Forensic Disclaimer: Semantic similarity scores reflect geometric proximity in "
            "embedding space and must not be interpreted as definitive proof of authenticity, "
            "veracity, or contradiction in judicial proceedings."
        ),
    }
