"""Unit and integration tests for Milestone 2B: Text Semantic Embedding Generation."""

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import numpy as np
import pytest
from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, init_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.processing_log import ProcessingLog
from app.schemas.case import CaseCreate
from app.schemas.embedding import (
    EmbeddingGenerateRequest,
    EmbeddingSearchRequest,
)
from app.schemas.extracted_feature import ExtractionTriggerRequest
from app.services.embedding_service import (
    DEFAULT_MODEL_NAME,
    DEFAULT_MODEL_REVISION,
    DEFAULT_EMBEDDING_DIM,
    TextEmbeddingService,
    compute_cosine_similarity,
)
from app.services.embedding_pipeline import (
    generate_evidence_embeddings,
    get_evidence_embeddings_status,
    get_evidence_embeddings_list,
    search_evidence_embeddings,
)
from app.services.feature_extraction import run_feature_extraction
from app.services.hasher import calculate_sha256
from app.services.ingestion import ingest_evidence_file
from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.evidence import (
    generate_embeddings_endpoint,
    get_embeddings_endpoint,
    get_embeddings_status_endpoint,
    search_embeddings,
    trigger_feature_extraction,
)


@pytest.fixture(scope="module")
def db_session():
    """Create test database session."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def test_case(db_session: Session):
    """Create a unique case for embedding tests."""
    case_in = CaseCreate(
        case_name="Milestone 2B Embedding Case",
        case_number=f"CAS-EMB-{int(datetime.now(timezone.utc).timestamp() * 1000)}",
        description="Testing dense semantic embeddings and cosine vector search.",
    )
    return create_case(case_in=case_in, db=db_session)


# =============================================================================
# 1. TextEmbeddingService & Mathematical Tests
# =============================================================================

def test_model_initialization_and_lazy_loading():
    """Verify singleton initialization, default CPU device, and lazy loading."""
    service = TextEmbeddingService.get_instance()
    assert service.dimension == 384
    assert service.device == "cpu"
    assert service.model_name == DEFAULT_MODEL_NAME
    assert service.model_revision == DEFAULT_MODEL_REVISION

    # Singleton verification
    service2 = TextEmbeddingService.get_instance()
    assert service is service2


def test_embedding_dimensions_and_vector_normalization():
    """Verify 384-dimensional vector output and L2 unit normalization (||v||_2 = 1.0)."""
    service = TextEmbeddingService.get_instance()
    sample_texts = [
        "Digital forensic extraction of volatile system RAM.",
        "Unauthorized lateral movement detected across VLAN 40.",
    ]
    vectors = service.encode_texts(sample_texts, batch_size=2, normalize=True)

    assert isinstance(vectors, np.ndarray)
    assert vectors.shape == (2, 384)
    assert vectors.dtype == np.float32

    # Verify unit norm for each generated vector
    norm_0 = float(np.linalg.norm(vectors[0]))
    norm_1 = float(np.linalg.norm(vectors[1]))
    assert pytest.approx(norm_0, 1e-4) == 1.0
    assert pytest.approx(norm_1, 1e-4) == 1.0


def test_empty_and_whitespace_text_handling():
    """Verify that empty strings and whitespace do not crash the tokenizer or model."""
    service = TextEmbeddingService.get_instance()
    texts = ["", "   ", "\n\t", "Valid forensic note."]
    vectors = service.encode_texts(texts, normalize=True)

    assert vectors.shape == (4, 384)
    assert not np.isnan(vectors).any()
    assert not np.isinf(vectors).any()

    # Empty array returns empty (0, 384)
    empty_vecs = service.encode_texts([])
    assert empty_vecs.shape == (0, 384)


def test_cosine_similarity_mathematics():
    """Verify cosine similarity mathematical axioms: identity, orthogonality, opposite."""
    # 1. Identity: identical normalized vectors must yield 1.0
    v1 = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    v2 = np.array([[1.0, 0.0, 0.0]], dtype=np.float32)
    assert pytest.approx(float(compute_cosine_similarity(v1, v2)[0]), 1e-5) == 1.0

    # 2. Opposite vectors must yield -1.0
    v_opp = np.array([[-1.0, 0.0, 0.0]], dtype=np.float32)
    assert pytest.approx(float(compute_cosine_similarity(v1, v_opp)[0]), 1e-5) == -1.0

    # 3. Orthogonal vectors must yield 0.0
    v_orth = np.array([[0.0, 1.0, 0.0]], dtype=np.float32)
    assert pytest.approx(float(compute_cosine_similarity(v1, v_orth)[0]), 1e-5) == 0.0

    # 4. Dimension mismatch raises ValueError
    v_bad = np.array([[1.0, 0.0]], dtype=np.float32)
    with pytest.raises(ValueError, match="Embedding space mismatch"):
        compute_cosine_similarity(v1, v_bad)

    # 5. Empty doc matrix returns empty array
    empty_res = compute_cosine_similarity(v1, np.empty((0, 3), dtype=np.float32))
    assert empty_res.size == 0


def test_model_loading_failure_handling():
    """Verify graceful handling when an invalid model identifier is provided."""
    service = TextEmbeddingService(model_name="nonexistent/fake-model-12345", device="cpu")
    with pytest.raises(RuntimeError, match="Failed to load embedding model"):
        service.get_model()

    # Subsequent calls immediately fail with cached loading error
    with pytest.raises(RuntimeError, match="previously failed to load"):
        service.get_model()


# =============================================================================
# 2. Database Persistence & Constraint Tests
# =============================================================================

def test_database_persistence_and_blob_serialization(db_session: Session, test_case: Case):
    """Verify float32 binary BLOB serialization and lossless array reconstruction."""
    # Ingest synthetic test evidence
    evidence = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(
            file=io.BytesIO(b"Confidential Server Log."),
            filename="server_log.txt",
        ),
        db=db_session,
    )

    test_vec = np.random.randn(384).astype(np.float32)
    test_vec = test_vec / np.linalg.norm(test_vec)

    emb = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name="sentence-transformers/all-MiniLM-L6-v2",
        model_version="main",
        chunk_text="Confidential Server Log.",
        processing_status="completed",
    )
    emb.set_vector(test_vec)

    assert emb.embedding_dimension == 384
    assert len(emb.embedding_vector) == 384 * 4  # 1536 bytes

    db_session.add(emb)
    db_session.commit()

    # Retrieve from DB and verify lossless byte-to-array reconstruction
    retrieved = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.id == emb.id)
        .first()
    )
    assert retrieved is not None
    assert retrieved.evidence_id == evidence.id
    reconstructed = retrieved.vector
    assert reconstructed.shape == (384,)
    assert reconstructed.dtype == np.float32
    assert np.allclose(reconstructed, test_vec, atol=1e-7)


def test_duplicate_prevention_unique_constraint(db_session: Session, test_case: Case):
    """Verify that duplicate embeddings for (evidence_id, chunk_index, model_name, model_version) are rejected."""
    evidence = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(
            file=io.BytesIO(b"Duplicate Test File."),
            filename="dup_test.txt",
        ),
        db=db_session,
    )

    emb1 = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name="test-model",
        model_version="v1",
        chunk_text="Chunk 0",
        processing_status="completed",
    )
    emb1.set_vector(np.ones(384, dtype=np.float32))
    db_session.add(emb1)
    db_session.commit()

    # Second insertion with exact same (evidence_id, chunk_index, model_name, model_version)
    emb2 = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name="test-model",
        model_version="v1",
        chunk_text="Chunk 0 Duplicate",
        processing_status="completed",
    )
    emb2.set_vector(np.ones(384, dtype=np.float32))
    db_session.add(emb2)

    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_allow_multiple_models_for_same_chunk(db_session: Session, test_case: Case):
    """Verify that multiple models/versions can coexist for the same chunk without collision."""
    evidence = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(
            file=io.BytesIO(b"Coexistence Test File."),
            filename="coexist_test.txt",
        ),
        db=db_session,
    )

    emb_v1 = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name="all-MiniLM-L6-v2",
        model_version="v1",
        chunk_text="Chunk 0 text",
        processing_status="completed",
    )
    emb_v1.set_vector(np.ones(384, dtype=np.float32))

    emb_v2 = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name="all-MiniLM-L6-v2",
        model_version="v2",
        chunk_text="Chunk 0 text",
        processing_status="completed",
    )
    emb_v2.set_vector(np.ones(384, dtype=np.float32))

    db_session.add_all([emb_v1, emb_v2])
    db_session.commit()

    count = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.evidence_id == evidence.id)
        .count()
    )
    assert count == 2


# =============================================================================
# 3. Embedding Pipeline & API Integration Tests
# =============================================================================

def test_pipeline_generate_and_search_embeddings(db_session: Session, test_case: Case):
    """End-to-end integration test: ingest documents, extract features, generate embeddings, and search."""
    # 1. Ingest Incident Report Document
    doc_text = (
        "CONFIDENTIAL FORENSIC INVESTIGATION REPORT\n\n"
        "Suspect was observed exfiltrating encrypted password databases from the primary database cluster.\n"
        "The attack vector originated from an unauthorized VPN session established at 03:14 UTC.\n\n"
        "Forensic evidence was preserved on immutable cold storage."
    )
    upload = UploadFile(
        file=io.BytesIO(doc_text.encode("utf-8")),
        filename="incident_report_alpha.txt",
    )
    evidence = ingest_evidence_file(case_id=test_case.id, upload_file=upload, db=db_session)

    # 2. Extract features (Milestone 2A)
    run_feature_extraction(evidence.id, db_session)

    # 3. Generate embeddings (Milestone 2B)
    gen_result = generate_evidence_embeddings(
        db=db_session,
        evidence_id=evidence.id,
        reprocess=False,
    )
    assert gen_result["status"] == "completed"
    assert gen_result["embedded_chunks"] >= 1
    assert gen_result["embedding_dimension"] == 384
    assert gen_result["model_name"] == DEFAULT_MODEL_NAME

    # 4. Check DB records
    db_embeddings = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.evidence_id == evidence.id)
        .all()
    )
    assert len(db_embeddings) == gen_result["embedded_chunks"]
    for emb in db_embeddings:
        assert emb.embedding_dimension == 384
        assert emb.vector.shape == (384,)

    # 5. Check ProcessingLog audit record
    log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == evidence.id,
            ProcessingLog.processing_stage == "embedding_generation",
        )
        .first()
    )
    assert log is not None
    assert log.status == "success"
    assert "Generated" in log.message

    # 6. Test Reprocessing (Idempotency)
    # Without reprocess=True
    repeat_res = generate_evidence_embeddings(db=db_session, evidence_id=evidence.id, reprocess=False)
    assert "already has" in repeat_res["message"]

    # With reprocess=True
    reprocess_res = generate_evidence_embeddings(db=db_session, evidence_id=evidence.id, reprocess=True)
    assert reprocess_res["embedded_chunks"] == gen_result["embedded_chunks"]
    final_count = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.evidence_id == evidence.id)
        .count()
    )
    assert final_count == gen_result["embedded_chunks"]  # Guaranteed no duplicate rows!

    # 7. Semantic Vector Search
    search_res = search_evidence_embeddings(
        db=db_session,
        query="stolen database passwords exfiltration",
        case_id=test_case.id,
        top_k=5,
    )
    assert search_res["total_matches"] >= 1
    top_hit = search_res["results"][0]
    assert top_hit["evidence_id"] == evidence.id
    assert "password" in top_hit["chunk_text"].lower() or "exfiltrating" in top_hit["chunk_text"].lower()
    assert top_hit["similarity_score"] > 0.35  # Strong semantic match!
    assert "Forensic Disclaimer" in search_res["disclaimer"]


def test_api_endpoints_embedding_workflow(db_session: Session, test_case: Case):
    """Verify FastAPI route handlers for generate, status, list, and search endpoints."""
    # Ingest document
    upload = UploadFile(
        file=io.BytesIO(b"Firewall rule change executed by compromised administrator account admin_ops."),
        filename="audit_log.txt",
    )
    evidence = ingest_evidence_file(case_id=test_case.id, upload_file=upload, db=db_session)
    run_feature_extraction(evidence.id, db_session)

    # 1. Status before embeddings
    status_pre = get_embeddings_status_endpoint(evidence_id=evidence.id, db=db_session)
    assert status_pre.has_embeddings is False
    assert status_pre.total_embeddings == 0

    # 2. Generate embeddings endpoint
    gen_resp = generate_embeddings_endpoint(
        evidence_id=evidence.id,
        payload=EmbeddingGenerateRequest(reprocess=False),
        db=db_session,
    )
    assert gen_resp.status == "completed"
    assert gen_resp.embedded_chunks >= 1

    # 3. Status after embeddings
    status_post = get_embeddings_status_endpoint(evidence_id=evidence.id, db=db_session)
    assert status_post.has_embeddings is True
    assert status_post.total_embeddings == gen_resp.embedded_chunks

    # 4. List embeddings endpoint
    items = get_embeddings_endpoint(evidence_id=evidence.id, db=db_session)
    assert len(items) == gen_resp.embedded_chunks
    assert items[0].embedding_dimension == 384

    # 5. Search endpoint
    search_req = EmbeddingSearchRequest(
        query="compromised administrator account breach",
        case_id=test_case.id,
        top_k=5,
    )
    search_resp = search_embeddings(payload=search_req, db=db_session)
    assert search_resp.total_matches >= 1
    assert search_resp.results[0].evidence_id == evidence.id
    assert "admin_ops" in search_resp.results[0].chunk_text


def test_sha256_integrity_unaffected_by_embedding_generation(db_session: Session, test_case: Case):
    """Verify that embedding generation is strictly read-only and does not alter evidence file bytes."""
    upload = UploadFile(
        file=io.BytesIO(b"Highly sensitive classified intelligence summary."),
        filename="classified_doc.txt",
    )
    evidence = ingest_evidence_file(case_id=test_case.id, upload_file=upload, db=db_session)
    run_feature_extraction(evidence.id, db_session)

    # Locate evidence file on disk
    from app.services.ingestion import get_case_upload_dir
    file_path = get_case_upload_dir(test_case.id) / evidence.stored_filename
    assert file_path.exists()

    # SHA-256 before embedding generation
    hash_before = calculate_sha256(file_path)

    # Generate embeddings
    generate_evidence_embeddings(db=db_session, evidence_id=evidence.id, reprocess=True)

    # SHA-256 after embedding generation
    hash_after = calculate_sha256(file_path)

    assert hash_before == hash_after
    assert hash_before.lower() == evidence.sha256_hash.lower()


# =============================================================================
# 4. Milestone 2B.1 — P0 Mandatory Case-Level Search Isolation Tests
# =============================================================================

PINNED_SHA = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


def test_search_missing_or_null_case_id_returns_422():
    """Verify missing or null case_id violates EmbeddingSearchRequest schema and OpenAPI 422 contract."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError
    from starlette.requests import Request
    from app.main import app

    # 1. Missing case_id must fail Pydantic validation (which FastAPI maps to HTTP 422)
    with pytest.raises(ValidationError) as exc_missing:
        EmbeddingSearchRequest.model_validate({"query": "ransomware payload"})
    assert any(err["loc"] == ("case_id",) for err in exc_missing.value.errors())

    # 2. Explicit null case_id must fail Pydantic validation (non-nullable int)
    with pytest.raises(ValidationError) as exc_null:
        EmbeddingSearchRequest.model_validate({"query": "ransomware payload", "case_id": None})
    assert any(err["loc"] == ("case_id",) for err in exc_null.value.errors())

    # 3. Verify FastAPI's validation exception handler returns HTTP 422 for this error
    from fastapi.exception_handlers import request_validation_exception_handler
    import inspect

    assert inspect.iscoroutinefunction(request_validation_exception_handler)
    rve = RequestValidationError(exc_missing.value.errors())
    assert jsonable_encoder(rve.errors())[0]["loc"] == ["case_id"]
    dummy_req = Request({"type": "http", "method": "POST", "path": "/api/v1/evidence/embeddings/search", "headers": []})
    coro = request_validation_exception_handler(dummy_req, rve)
    try:
        coro.send(None)
    except StopIteration as stop:
        assert stop.value.status_code == 422

    # 4. Verify FastAPI OpenAPI schema and both mounted paths enforce mandatory non-nullable case_id
    openapi_schema = app.openapi()
    req_schema = openapi_schema["components"]["schemas"]["EmbeddingSearchRequest"]
    assert "case_id" in req_schema["required"]
    assert req_schema["properties"]["case_id"]["type"] == "integer"

    for mount_path in ("/api/evidence/embeddings/search", "/api/v1/evidence/embeddings/search"):
        assert mount_path in openapi_schema["paths"]
        post_op = openapi_schema["paths"][mount_path]["post"]
        body_ref = post_op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        assert body_ref.endswith("/EmbeddingSearchRequest")
        assert "422" in post_op["responses"]


def test_search_invalid_case_id_returns_404(db_session: Session):
    """Verify non-existent case_id raises HTTPException(404) at API and LookupError in pipeline."""
    from fastapi import HTTPException

    non_existent_case_id = 99999999
    req = EmbeddingSearchRequest(query="ransomware payload", case_id=non_existent_case_id)
    with pytest.raises(HTTPException) as exc_info:
        search_embeddings(payload=req, db=db_session)
    assert exc_info.value.status_code == 404
    assert str(non_existent_case_id) in exc_info.value.detail

    with pytest.raises(LookupError, match=str(non_existent_case_id)):
        search_evidence_embeddings(
            db=db_session,
            query="ransomware payload",
            case_id=non_existent_case_id,
        )


def test_search_service_rejects_missing_case_id_at_call_boundary(db_session: Session):
    """Verify direct Python callers cannot bypass case isolation."""
    # Omitting case_id fails Python signature binding
    with pytest.raises(TypeError):
        search_evidence_embeddings(db=db_session, query="test")  # type: ignore[call-arg]

    # Explicit None fails runtime guard
    with pytest.raises(ValueError, match="case_id is mandatory"):
        search_evidence_embeddings(db=db_session, query="test", case_id=None)  # type: ignore[arg-type]


def test_cross_case_isolation_strictly_enforced(db_session: Session):
    """Verify Case A searches cannot return Case B evidence and vice versa, even for identical text."""
    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    case_a = create_case(
        case_in=CaseCreate(
            case_name="Isolation Alpha Case",
            case_number=f"CAS-ISO-A-{ts}",
            description="Case A isolation check",
        ),
        db=db_session,
    )
    case_b = create_case(
        case_in=CaseCreate(
            case_name="Isolation Beta Case",
            case_number=f"CAS-ISO-B-{ts}",
            description="Case B isolation check",
        ),
        db=db_session,
    )

    # Identical high-similarity forensic phrase across both cases + unique case markers
    ev_a = ingest_evidence_file(
        case_id=case_a.id,
        upload_file=UploadFile(
            file=io.BytesIO(
                b"Cryptographic ledger transfer authorized via secret token ALPHA-ONLY-991."
            ),
            filename="alpha_ledger.txt",
        ),
        db=db_session,
    )
    ev_b = ingest_evidence_file(
        case_id=case_b.id,
        upload_file=UploadFile(
            file=io.BytesIO(
                b"Cryptographic ledger transfer authorized via secret token BETA-ONLY-882."
            ),
            filename="beta_ledger.txt",
        ),
        db=db_session,
    )

    run_feature_extraction(ev_a.id, db_session)
    run_feature_extraction(ev_b.id, db_session)
    generate_evidence_embeddings(db=db_session, evidence_id=ev_a.id)
    generate_evidence_embeddings(db=db_session, evidence_id=ev_b.id)

    # 1. Search Case A for shared topic via endpoint -> must return ONLY Case A evidence
    res_a = search_embeddings(
        payload=EmbeddingSearchRequest(
            query="cryptographic ledger transfer secret token",
            case_id=case_a.id,
            top_k=10,
        ),
        db=db_session,
    )
    assert res_a.total_matches >= 1
    assert all(item.case_id == case_a.id for item in res_a.results)
    assert all(item.evidence_id != ev_b.id for item in res_a.results)

    # 2. Search Case A explicitly for Case B's secret keyword -> must NOT return Case B evidence
    res_a_for_b = search_embeddings(
        payload=EmbeddingSearchRequest(
            query="BETA-ONLY-882",
            case_id=case_a.id,
            top_k=10,
        ),
        db=db_session,
    )
    for item in res_a_for_b.results:
        assert item.case_id == case_a.id
        assert item.evidence_id != ev_b.id

    # 3. Search Case B -> must return ONLY Case B evidence, never Case A
    res_b = search_embeddings(
        payload=EmbeddingSearchRequest(
            query="cryptographic ledger transfer ALPHA-ONLY-991",
            case_id=case_b.id,
            top_k=10,
        ),
        db=db_session,
    )
    assert res_b.total_matches >= 1
    assert all(item.case_id == case_b.id for item in res_b.results)
    assert all(item.evidence_id != ev_a.id for item in res_b.results)

    # 4. Cross-case evidence_id probe (Case A scope + Case B evidence_id) -> 0 matches
    res_probe = search_embeddings(
        payload=EmbeddingSearchRequest(
            query="cryptographic ledger transfer",
            case_id=case_a.id,
            evidence_id=ev_b.id,
            top_k=10,
        ),
        db=db_session,
    )
    assert res_probe.total_matches == 0
    assert res_probe.results == []


# =============================================================================
# 5. Milestone 2B.1 — P1 Immutable Pinned Model Revision Tests
# =============================================================================

def test_pinned_model_revision_constant_and_loader_call(monkeypatch):
    """Verify DEFAULT_MODEL_REVISION is pinned to the immutable commit SHA and passed to SentenceTransformer."""
    import sentence_transformers

    assert DEFAULT_MODEL_REVISION == PINNED_SHA

    captured_calls = []

    class DummyModel:
        def get_sentence_embedding_dimension(self):
            return 384

        def encode(self, texts, **kwargs):
            return np.ones((len(texts), 384), dtype=np.float32)

    def fake_sentence_transformer(model_name, **kwargs):
        captured_calls.append({"model_name": model_name, "kwargs": kwargs})
        return DummyModel()

    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", fake_sentence_transformer)

    TextEmbeddingService.reset_instance()
    try:
        svc = TextEmbeddingService.get_instance()
        assert svc.model_revision == PINNED_SHA
        svc.get_model()
        assert len(captured_calls) == 1
        assert captured_calls[0]["model_name"] == DEFAULT_MODEL_NAME
        assert captured_calls[0]["kwargs"]["revision"] == PINNED_SHA
        assert captured_calls[0]["kwargs"]["local_files_only"] is True
    finally:
        TextEmbeddingService.reset_instance()


def test_offline_load_uses_pinned_revision_and_stores_sha_in_db(db_session: Session, test_case: Case):
    """Verify the real model loads offline using pinned SHA and persists exact SHA into evidence_embeddings."""
    TextEmbeddingService.reset_instance()
    service = TextEmbeddingService.get_instance()
    assert service.model_revision == PINNED_SHA

    upload = UploadFile(
        file=io.BytesIO(b"Immutable revision forensic verification note."),
        filename="pinned_sha_note.txt",
    )
    evidence = ingest_evidence_file(case_id=test_case.id, upload_file=upload, db=db_session)
    run_feature_extraction(evidence.id, db_session)

    gen_res = generate_evidence_embeddings(db=db_session, evidence_id=evidence.id)
    assert gen_res["model_version"] == PINNED_SHA

    rows = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.evidence_id == evidence.id)
        .all()
    )
    assert len(rows) >= 1
    assert all(r.model_version == PINNED_SHA for r in rows)

    log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == evidence.id,
            ProcessingLog.processing_stage == "embedding_generation",
        )
        .first()
    )
    assert log is not None
    assert PINNED_SHA in log.message

    search_res = search_evidence_embeddings(
        db=db_session,
        query="Immutable revision verification",
        case_id=test_case.id,
    )
    assert search_res["model_version"] == PINNED_SHA
    assert search_res["total_matches"] >= 1
    assert search_res["results"][0]["model_version"] == PINNED_SHA


def test_old_main_embeddings_preserved_and_isolated_from_pinned_sha(db_session: Session, test_case: Case):
    """Verify legacy 'main' records remain untouched, coexist safely, and are excluded from pinned SHA search."""
    upload = UploadFile(
        file=io.BytesIO(b"Legacy main revision evidence document containing UNIQUE-LEGACY-MARKER-404."),
        filename="legacy_coexistence.txt",
    )
    evidence = ingest_evidence_file(case_id=test_case.id, upload_file=upload, db=db_session)
    run_feature_extraction(evidence.id, db_session)

    # Insert a simulated pre-remediation legacy record labeled with model_version='main'
    legacy_vec = np.ones(384, dtype=np.float32)
    legacy_vec = legacy_vec / np.linalg.norm(legacy_vec)
    legacy_emb = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=0,
        modality="document",
        model_name=DEFAULT_MODEL_NAME,
        model_version="main",
        chunk_text="Legacy main chunk UNIQUE-LEGACY-MARKER-404",
        processing_status="completed",
    )
    legacy_emb.set_vector(legacy_vec)
    db_session.add(legacy_emb)
    db_session.commit()

    # 1. Search using current pinned SHA -> must NOT return or compare the 'main' vector
    search_before_gen = search_evidence_embeddings(
        db=db_session,
        query="UNIQUE-LEGACY-MARKER-404",
        case_id=test_case.id,
        evidence_id=evidence.id,
    )
    assert search_before_gen["total_matches"] == 0

    # 2. Generate new pinned-SHA embeddings for the SAME evidence item
    gen_res = generate_evidence_embeddings(db=db_session, evidence_id=evidence.id, reprocess=False)
    assert gen_res["model_version"] == PINNED_SHA
    assert gen_res["embedded_chunks"] >= 1

    # 3. Verify BOTH 'main' and pinned SHA records coexist untouched in DB
    all_rows = (
        db_session.query(EvidenceEmbedding)
        .filter(EvidenceEmbedding.evidence_id == evidence.id)
        .all()
    )
    versions = {r.model_version for r in all_rows}
    assert "main" in versions
    assert PINNED_SHA in versions

    # 4. Search returns ONLY the pinned SHA records, never 'main'
    search_after_gen = search_evidence_embeddings(
        db=db_session,
        query="UNIQUE-LEGACY-MARKER-404",
        case_id=test_case.id,
        evidence_id=evidence.id,
    )
    assert search_after_gen["total_matches"] >= 1
    assert all(r["model_version"] == PINNED_SHA for r in search_after_gen["results"])


def test_model_load_failure_does_not_fallback_to_main(monkeypatch):
    """Verify loader failures never silently fall back to 'main' or mutate model_revision."""
    import sentence_transformers

    seen_revisions = []

    def always_fail(model_name, **kwargs):
        seen_revisions.append(kwargs.get("revision"))
        raise OSError("Simulated missing revision snapshot offline")

    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", always_fail)

    bad_rev = "0000000000000000000000000000000000000000"
    svc = TextEmbeddingService(model_name=DEFAULT_MODEL_NAME, model_revision=bad_rev, device="cpu")
    with pytest.raises(RuntimeError, match="Failed to load embedding model"):
        svc.get_model()

    # Must have only attempted bad_rev (local_files_only=True then False), never 'main'
    assert len(seen_revisions) == 2
    assert all(r == bad_rev for r in seen_revisions)
    assert "main" not in seen_revisions
    assert svc.model_revision == bad_rev

    # Empty/blank revision is rejected outright
    with pytest.raises(ValueError, match="model_revision"):
        TextEmbeddingService(model_name=DEFAULT_MODEL_NAME, model_revision="   ")
