"""Unit, integration, isolation, and real-CPU smoke tests for Milestone 2C: Visual CLIP Embedding Pipeline."""

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import numpy as np
import pytest
import torch
from fastapi import HTTPException, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.image_search import (
    generate_image_embedding_endpoint,
    get_image_embedding_status_endpoint,
    search_text_to_image_endpoint,
    search_visual_similarity_endpoint,
)
from app.core.database import SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.processing_log import ProcessingLog
from app.schemas.case import CaseCreate
from app.schemas.image_embedding import (
    FORENSIC_VISUAL_SEARCH_DISCLAIMER,
    ImageEmbeddingGenerateRequest,
    TextToImageSearchRequest,
    VisualSearchRequest,
)
from app.services.hasher import calculate_sha256
from app.services.image_embedding_pipeline import (
    IMAGE_EMBEDDING_CHUNK_INDEX,
    IMAGE_MODALITY,
    generate_image_embedding,
    get_image_embedding_status,
    search_images_by_image,
    search_images_by_text,
)
from app.services.image_embedding_service import (
    DEFAULT_CLIP_EMBEDDING_DIM,
    DEFAULT_CLIP_MODEL_NAME,
    DEFAULT_CLIP_MODEL_REVISION,
    ImageEmbeddingService,
    validate_and_load_rgb_image,
)
from app.services.ingestion import get_case_upload_dir, ingest_evidence_file


PINNED_CLIP_SHA = "3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268"


def _make_image_bytes(color: tuple, fmt: str, mode: str = "RGB", size=(128, 128)) -> bytes:
    """Create valid in-memory JPEG, PNG, WEBP, or BMP image bytes."""
    img = Image.new("RGB", size, color=color)
    if mode != "RGB":
        img = img.convert(mode)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class _MockCLIPProcessor:
    """Fast deterministic mock CLIPProcessor for unit tests."""

    def __call__(self, images=None, text=None, return_tensors="pt", padding=True, truncation=True):
        out = {}
        if images is not None:
            imgs = images if isinstance(images, list) else [images]
            # Mean RGB channel signatures shape (N, 3, 2, 2)
            tensors = []
            for im in imgs:
                arr = np.asarray(im.resize((2, 2)), dtype=np.float32) / 255.0
                tensors.append(np.transpose(arr, (2, 0, 1)))
            out["pixel_values"] = torch.tensor(np.stack(tensors), dtype=torch.float32)
        if text is not None:
            strs = text if isinstance(text, list) else [text]
            out["texts"] = strs
            out["input_ids"] = torch.ones((len(strs), 4), dtype=torch.long)
            out["attention_mask"] = torch.ones((len(strs), 4), dtype=torch.long)
        return out


class _MockCLIPModel:
    """Fast deterministic mock CLIPModel projecting RGB colors and color keywords to shared 512-dim space."""

    class config:
        projection_dim = 512

    def eval(self):
        return self

    def to(self, device):
        return self

    def get_image_features(self, pixel_values, **kwargs):
        # Project average RGB into first 3 dims of 512-dim vector
        rgb_means = pixel_values.mean(dim=(2, 3))  # (N, 3)
        vec = torch.zeros((rgb_means.shape[0], 512), dtype=torch.float32)
        vec[:, :3] = rgb_means + 0.01
        return vec

    def get_text_features(self, input_ids, attention_mask=None, texts=None, **kwargs):
        batch = input_ids.shape[0]
        vec = torch.zeros((batch, 512), dtype=torch.float32)
        if texts:
            for i, t in enumerate(texts):
                low = t.lower()
                if "red" in low or "crimson" in low:
                    vec[i, 0] = 1.0
                elif "green" in low or "emerald" in low:
                    vec[i, 1] = 1.0
                elif "blue" in low or "ocean" in low:
                    vec[i, 2] = 1.0
                else:
                    vec[i, 0] = 0.5
                    vec[i, 1] = 0.5
                    vec[i, 2] = 0.5
        else:
            vec[:, :3] = 0.5
        return vec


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
    """Create a unique investigation case for image embedding tests."""
    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    case_in = CaseCreate(
        case_name="Milestone 2C Visual Case",
        case_number=f"CAS-VIS-{ts}",
        description="Testing CLIP image embeddings and visual similarity search.",
    )
    return create_case(case_in=case_in, db=db_session)


@pytest.fixture
def mocked_clip_service():
    """Provide fast deterministic mocked CLIP service without touching singleton permanently."""
    ImageEmbeddingService.reset_instance()
    svc = ImageEmbeddingService.get_instance()
    svc.set_mock_model(_MockCLIPModel(), _MockCLIPProcessor(), dimension=512)
    yield svc
    ImageEmbeddingService.reset_instance()


# =============================================================================
# 1. Service Initialization, Pinned Revision, Preprocessing & Serialization Tests
# =============================================================================

def test_clip_initialization_lazy_loading_and_pinned_revision(monkeypatch):
    """Verify lazy loading, CPU default, singleton keying, and pinned revision passed to Transformers."""
    import transformers

    ImageEmbeddingService.reset_instance()
    svc = ImageEmbeddingService.get_instance()
    assert svc.is_loaded() is False
    assert svc.device == "cpu"
    assert svc.dimension == DEFAULT_CLIP_EMBEDDING_DIM == 512
    assert svc.model_name == DEFAULT_CLIP_MODEL_NAME
    assert svc.model_revision == DEFAULT_CLIP_MODEL_REVISION == PINNED_CLIP_SHA

    # Empty revision must be rejected
    with pytest.raises(ValueError, match="model_revision"):
        ImageEmbeddingService(model_revision="  ")

    seen_calls = []

    def fake_proc_from_pretrained(name, **kwargs):
        seen_calls.append(("proc", name, kwargs))
        return _MockCLIPProcessor()

    def fake_model_from_pretrained(name, **kwargs):
        seen_calls.append(("model", name, kwargs))
        return _MockCLIPModel()

    monkeypatch.setattr(transformers.CLIPProcessor, "from_pretrained", fake_proc_from_pretrained)
    monkeypatch.setattr(transformers.CLIPModel, "from_pretrained", fake_model_from_pretrained)

    try:
        model, proc = svc.get_model_and_processor()
        assert svc.is_loaded() is True
        assert len(seen_calls) == 2
        assert all(c[1] == DEFAULT_CLIP_MODEL_NAME for c in seen_calls)
        assert all(c[2]["revision"] == PINNED_CLIP_SHA for c in seen_calls)
        assert all(c[2]["local_files_only"] is True for c in seen_calls)
    finally:
        ImageEmbeddingService.reset_instance()


def test_clip_loader_failure_does_not_fallback_to_main(monkeypatch):
    """Verify CLIP loader errors raise RuntimeError immediately without mutating revision."""
    import transformers

    seen_revisions = []

    def fail_proc(name, **kwargs):
        seen_revisions.append(kwargs.get("revision"))
        raise OSError("Simulated offline missing snapshot")

    monkeypatch.setattr(transformers.CLIPProcessor, "from_pretrained", fail_proc)

    bad_rev = "1111111111111111111111111111111111111111"
    svc = ImageEmbeddingService(model_name=DEFAULT_CLIP_MODEL_NAME, model_revision=bad_rev, device="cpu")
    with pytest.raises(RuntimeError, match="Failed to load CLIP model"):
        svc.get_model_and_processor()

    assert len(seen_revisions) == 2
    assert all(r == bad_rev for r in seen_revisions)
    assert "main" not in seen_revisions
    assert svc.model_revision == bad_rev

    # Cached failure raises immediately
    with pytest.raises(RuntimeError, match="previously failed to load"):
        svc.get_model_and_processor()


def test_image_preprocessing_rgb_formats_and_validation(tmp_path: Path):
    """Verify JPEG, PNG (RGBA), WEBP (RGB), grayscale, and rejection of corrupted/unsupported images."""
    # Valid JPEG, PNG (RGBA), WEBP
    jpg_path = tmp_path / "photo.jpg"
    png_path = tmp_path / "alpha.png"
    webp_path = tmp_path / "scene.webp"
    gray_png = tmp_path / "gray.png"

    jpg_path.write_bytes(_make_image_bytes((200, 30, 30), "JPEG"))
    png_path.write_bytes(_make_image_bytes((30, 200, 30), "PNG", mode="RGBA"))
    webp_path.write_bytes(_make_image_bytes((30, 30, 200), "WEBP"))
    gray_png.write_bytes(_make_image_bytes((100, 100, 100), "PNG", mode="L"))

    for p in (jpg_path, png_path, webp_path, gray_png):
        img = validate_and_load_rgb_image(p)
        assert img.mode == "RGB"
        assert img.size == (128, 128)

    # Unsupported format (BMP)
    bmp_path = tmp_path / "unsupported.bmp"
    bmp_path.write_bytes(_make_image_bytes((10, 10, 10), "BMP"))
    with pytest.raises(ValueError, match="Unsupported image format"):
        validate_and_load_rgb_image(bmp_path)

    # Empty 0-byte file
    empty_path = tmp_path / "empty.png"
    empty_path.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        validate_and_load_rgb_image(empty_path)

    # Corrupted PNG bytes
    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(b"\x89PNG\r\n\x1a\nTHIS_IS_CORRUPTED_TRUNCATED_GARBAGE")
    with pytest.raises(ValueError, match="Corrupted"):
        validate_and_load_rgb_image(corrupt_path)


def test_vector_dimensions_l2_normalization_and_float32_serialization(
    mocked_clip_service: ImageEmbeddingService,
    tmp_path: Path,
):
    """Verify 512-dim float32 output, unit norm, and lossless BLOB roundtrip."""
    p1 = tmp_path / "a.jpg"
    p2 = tmp_path / "b.webp"
    p1.write_bytes(_make_image_bytes((255, 0, 0), "JPEG"))
    p2.write_bytes(_make_image_bytes((0, 0, 255), "WEBP"))

    vecs = mocked_clip_service.encode_images([p1, p2], batch_size=2, normalize=True)
    assert vecs.shape == (2, 512)
    assert vecs.dtype == np.float32
    assert pytest.approx(float(np.linalg.norm(vecs[0])), 1e-5) == 1.0
    assert pytest.approx(float(np.linalg.norm(vecs[1])), 1e-5) == 1.0

    # Empty list returns (0, 512)
    empty_vecs = mocked_clip_service.encode_images([])
    assert empty_vecs.shape == (0, 512)

    # Serialization roundtrip
    emb = EvidenceEmbedding(
        evidence_id=1,
        chunk_index=0,
        modality=IMAGE_MODALITY,
        model_name=DEFAULT_CLIP_MODEL_NAME,
        model_version=PINNED_CLIP_SHA,
        processing_status="completed",
    )
    emb.set_vector(vecs[0])
    assert emb.embedding_dimension == 512
    assert len(emb.embedding_vector) == 512 * 4  # 2048 bytes
    assert np.allclose(emb.vector, vecs[0], atol=1e-7)


# =============================================================================
# 2. Database Persistence, Duplication, Corruption & Integrity Tests
# =============================================================================

def test_image_embedding_persistence_idempotency_and_processing_log(
    db_session: Session,
    test_case: Case,
    mocked_clip_service: ImageEmbeddingService,
):
    """Verify DB storage, duplicate prevention, ProcessingLog, and unchanged SHA-256."""
    png_bytes = _make_image_bytes((220, 40, 40), "PNG", mode="RGBA")
    ev = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(file=io.BytesIO(png_bytes), filename="scene_evidence.png"),
        db=db_session,
    )

    file_path = get_case_upload_dir(test_case.id) / ev.stored_filename
    hash_before = calculate_sha256(file_path)

    # Status before generation
    pre_status = get_image_embedding_status_endpoint(evidence_id=ev.id, db=db_session)
    assert pre_status.has_embedding is False
    assert pre_status.processing_status == "pending"

    # Generate via endpoint
    gen_resp = generate_image_embedding_endpoint(
        evidence_id=ev.id,
        payload=ImageEmbeddingGenerateRequest(reprocess=False),
        db=db_session,
    )
    assert gen_resp.modality == "image"
    assert gen_resp.chunk_index == IMAGE_EMBEDDING_CHUNK_INDEX == 0
    assert gen_resp.model_name == DEFAULT_CLIP_MODEL_NAME
    assert gen_resp.model_version == PINNED_CLIP_SHA
    assert gen_resp.embedding_dimension == 512
    assert gen_resp.status == "completed"

    # SHA-256 unchanged
    hash_after = calculate_sha256(file_path)
    assert hash_before == hash_after == ev.sha256_hash.lower()

    # Status after generation
    post_status = get_image_embedding_status_endpoint(evidence_id=ev.id, db=db_session)
    assert post_status.has_embedding is True
    assert post_status.model_version == PINNED_CLIP_SHA
    assert post_status.embedding_dimension == 512

    # Idempotency (no reprocess)
    repeat_resp = generate_image_embedding_endpoint(
        evidence_id=ev.id,
        payload=ImageEmbeddingGenerateRequest(reprocess=False),
        db=db_session,
    )
    assert "already has" in repeat_resp.message

    # Reprocess replaces without duplicating rows
    reproc_resp = generate_image_embedding_endpoint(
        evidence_id=ev.id,
        payload=ImageEmbeddingGenerateRequest(reprocess=True),
        db=db_session,
    )
    assert reproc_resp.status == "completed"

    rows = (
        db_session.query(EvidenceEmbedding)
        .filter(
            EvidenceEmbedding.evidence_id == ev.id,
            EvidenceEmbedding.modality == IMAGE_MODALITY,
        )
        .all()
    )
    assert len(rows) == 1
    assert rows[0].chunk_text is None

    # ProcessingLog audit entry recorded
    log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == ev.id,
            ProcessingLog.processing_stage == "image_embedding_generation",
            ProcessingLog.status == "success",
        )
        .first()
    )
    assert log is not None
    assert PINNED_CLIP_SHA in log.message

    # Direct duplicate DB insert rejected by UniqueConstraint
    dup = EvidenceEmbedding(
        evidence_id=ev.id,
        chunk_index=0,
        modality=IMAGE_MODALITY,
        model_name=DEFAULT_CLIP_MODEL_NAME,
        model_version=PINNED_CLIP_SHA,
        processing_status="completed",
    )
    dup.set_vector(np.ones(512, dtype=np.float32))
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_corrupted_and_non_image_evidence_rejection(
    db_session: Session,
    test_case: Case,
    mocked_clip_service: ImageEmbeddingService,
):
    """Verify corrupted image bytes and non-IMAGE files fail cleanly with HTTP 400 and error logs."""
    # 1. Non-image (TXT) evidence rejected
    txt_ev = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(file=io.BytesIO(b"Plain text log"), filename="notes.txt"),
        db=db_session,
    )
    with pytest.raises(HTTPException) as exc_txt:
        generate_image_embedding_endpoint(evidence_id=txt_ev.id, db=db_session)
    assert exc_txt.value.status_code == 400

    # 2. Corrupted PNG (valid magic header so ingestion passes, corrupted body fails Pillow verify)
    bad_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    corrupt_ev = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(file=io.BytesIO(bad_png), filename="broken_image.png"),
        db=db_session,
    )
    with pytest.raises(HTTPException) as exc_bad:
        generate_image_embedding_endpoint(evidence_id=corrupt_ev.id, db=db_session)
    assert exc_bad.value.status_code == 400
    assert "Image validation failed" in exc_bad.value.detail

    err_log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == corrupt_ev.id,
            ProcessingLog.processing_stage == "image_embedding_generation",
            ProcessingLog.status == "error",
        )
        .first()
    )
    assert err_log is not None


# =============================================================================
# 3. Visual Search, Text-to-Image Search, Isolation & Revision Boundary Tests
# =============================================================================

def test_visual_and_text_to_image_search_and_isolation(
    db_session: Session,
    mocked_clip_service: ImageEmbeddingService,
):
    """Verify visual similarity, text-to-image CLIP search, revision isolation, and case isolation."""
    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    case_a = create_case(
        case_in=CaseCreate(case_name="Visual Case A", case_number=f"CAS-VA-{ts}"),
        db=db_session,
    )
    case_b = create_case(
        case_in=CaseCreate(case_name="Visual Case B", case_number=f"CAS-VB-{ts}"),
        db=db_session,
    )

    # Case A: red_1 (JPG), red_2 (WEBP), blue (PNG)
    ev_a_red1 = ingest_evidence_file(
        case_id=case_a.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((240, 10, 10), "JPEG")), filename="red_car.jpg"),
        db=db_session,
    )
    ev_a_red2 = ingest_evidence_file(
        case_id=case_a.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((230, 20, 20), "WEBP")), filename="red_truck.webp"),
        db=db_session,
    )
    ev_a_blue = ingest_evidence_file(
        case_id=case_a.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((10, 10, 240), "PNG")), filename="blue_sky.png"),
        db=db_session,
    )

    # Case B: red image (should NEVER appear in Case A search)
    ev_b_red = ingest_evidence_file(
        case_id=case_b.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((250, 5, 5), "JPEG")), filename="secret_case_b_red.jpg"),
        db=db_session,
    )

    for ev in (ev_a_red1, ev_a_red2, ev_a_blue, ev_b_red):
        generate_image_embedding(db=db_session, evidence_id=ev.id)

    # Insert an incompatible legacy CLIP revision record into Case A to verify revision isolation
    legacy_emb = EvidenceEmbedding(
        evidence_id=ev_a_blue.id,
        chunk_index=0,
        modality=IMAGE_MODALITY,
        model_name=DEFAULT_CLIP_MODEL_NAME,
        model_version="legacy-unpinned-clip-v0",
        processing_status="completed",
    )
    legacy_vec = np.ones(512, dtype=np.float32)
    legacy_emb.set_vector(legacy_vec / np.linalg.norm(legacy_vec))
    db_session.add(legacy_emb)
    db_session.commit()

    # 1. Image-to-Image Search in Case A (source = ev_a_red1)
    vis_resp = search_visual_similarity_endpoint(
        payload=VisualSearchRequest(evidence_id=ev_a_red1.id, case_id=case_a.id, top_k=10),
        db=db_session,
    )
    assert vis_resp.search_mode == "visual"
    assert vis_resp.model_version == PINNED_CLIP_SHA
    assert vis_resp.disclaimer == FORENSIC_VISUAL_SEARCH_DISCLAIMER
    # Self excluded by default; red_2 ranked above blue; Case B never appears; legacy revision never appears
    result_ids = [r.evidence_id for r in vis_resp.results]
    assert ev_a_red1.id not in result_ids
    assert ev_b_red.id not in result_ids
    assert result_ids[0] == ev_a_red2.id
    assert all(r.case_id == case_a.id for r in vis_resp.results)
    assert all(r.model_version == PINNED_CLIP_SHA for r in vis_resp.results)

    # include_self=True puts source image at rank #1
    vis_self = search_visual_similarity_endpoint(
        payload=VisualSearchRequest(evidence_id=ev_a_red1.id, case_id=case_a.id, include_self=True, top_k=10),
        db=db_session,
    )
    assert vis_self.results[0].evidence_id == ev_a_red1.id
    assert pytest.approx(vis_self.results[0].similarity_score, 1e-3) == 1.0

    # 2. Text-to-Image Search in Case A for "blue ocean" -> ev_a_blue ranked #1
    txt_resp = search_text_to_image_endpoint(
        payload=TextToImageSearchRequest(query="blue ocean", case_id=case_a.id, top_k=10),
        db=db_session,
    )
    assert txt_resp.search_mode == "text_to_image"
    assert txt_resp.results[0].evidence_id == ev_a_blue.id
    assert all(r.case_id == case_a.id for r in txt_resp.results)
    assert ev_b_red.id not in [r.evidence_id for r in txt_resp.results]
    assert txt_resp.disclaimer == FORENSIC_VISUAL_SEARCH_DISCLAIMER

    # 3. Cross-case visual probe (Case A scope with Case B evidence_id) -> HTTP 404
    with pytest.raises(HTTPException) as exc_cross:
        search_visual_similarity_endpoint(
            payload=VisualSearchRequest(evidence_id=ev_b_red.id, case_id=case_a.id),
            db=db_session,
        )
    assert exc_cross.value.status_code == 404


def test_missing_embeddings_empty_queries_missing_and_invalid_case_id(
    db_session: Session,
    test_case: Case,
    mocked_clip_service: ImageEmbeddingService,
):
    """Verify validation errors (422), missing cases (404), empty queries, and missing embeddings."""
    # 1. Missing or null case_id -> 422 contract
    for schema_cls, sample in (
        (VisualSearchRequest, {"evidence_id": 1}),
        (TextToImageSearchRequest, {"query": "red vehicle"}),
    ):
        with pytest.raises(ValidationError) as exc_missing:
            schema_cls.model_validate(sample)
        assert any(err["loc"] == ("case_id",) for err in exc_missing.value.errors())

        with pytest.raises(ValidationError) as exc_null:
            schema_cls.model_validate({**sample, "case_id": None})
        assert any(err["loc"] == ("case_id",) for err in exc_null.value.errors())

    # Verify FastAPI exception handler emits 422
    with pytest.raises(ValidationError) as exc_v:
        TextToImageSearchRequest.model_validate({"query": "red vehicle"})
    rve = RequestValidationError(exc_v.value.errors())
    dummy_req = Request({"type": "http", "method": "POST", "path": "/api/image-search/text", "headers": []})
    coro = request_validation_exception_handler(dummy_req, rve)
    try:
        coro.send(None)
    except StopIteration as stop:
        assert stop.value.status_code == 422

    # Verify OpenAPI paths include both /api/image-search/* and /api/v1/image-search/*
    openapi = app.openapi()
    for path in (
        "/api/image-search/visual",
        "/api/v1/image-search/visual",
        "/api/image-search/text",
        "/api/v1/image-search/text",
    ):
        assert path in openapi["paths"]

    # 2. Empty / whitespace search queries rejected
    with pytest.raises(ValidationError):
        TextToImageSearchRequest.model_validate({"query": "", "case_id": test_case.id})
    with pytest.raises(ValidationError):
        TextToImageSearchRequest.model_validate({"query": "   \t\n", "case_id": test_case.id})
    with pytest.raises(ValueError, match="empty"):
        search_images_by_text(db=db_session, query="   ", case_id=test_case.id)

    # 3. Invalid case_id -> 404
    with pytest.raises(HTTPException) as exc_vis_404:
        search_visual_similarity_endpoint(
            payload=VisualSearchRequest(evidence_id=1, case_id=987654321),
            db=db_session,
        )
    assert exc_vis_404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_txt_404:
        search_text_to_image_endpoint(
            payload=TextToImageSearchRequest(query="camera", case_id=987654321),
            db=db_session,
        )
    assert exc_txt_404.value.status_code == 404

    # 4. Missing embeddings handled gracefully
    # 4a. Text-to-image on empty case returns 0 matches gracefully
    empty_txt = search_text_to_image_endpoint(
        payload=TextToImageSearchRequest(query="laptop on desk", case_id=test_case.id),
        db=db_session,
    )
    assert empty_txt.total_matches == 0
    assert empty_txt.results == []

    # 4b. Image-to-image on unembedded image returns clear HTTP 400
    unembedded_ev = ingest_evidence_file(
        case_id=test_case.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((50, 50, 50), "PNG")), filename="unembedded.png"),
        db=db_session,
    )
    with pytest.raises(HTTPException) as exc_missing_emb:
        search_visual_similarity_endpoint(
            payload=VisualSearchRequest(evidence_id=unembedded_ev.id, case_id=test_case.id),
            db=db_session,
        )
    assert exc_missing_emb.value.status_code == 400
    assert "Generate image embeddings first" in exc_missing_emb.value.detail


# =============================================================================
# 4. Real CPU CLIP Inference Smoke Test (Offline Pinned Cache)
# =============================================================================

def test_real_clip_cpu_smoke_end_to_end(db_session: Session):
    """Smoke test executing real openai/clip-vit-base-patch32 CPU inference offline."""
    ImageEmbeddingService.reset_instance()
    svc = ImageEmbeddingService.get_instance()
    try:
        svc.get_model_and_processor()
    except RuntimeError as e:
        pytest.skip(f"Local CLIP cache unavailable for smoke test: {e}")

    assert svc.dimension == 512
    assert svc.model_revision == PINNED_CLIP_SHA

    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    case_smoke = create_case(
        case_in=CaseCreate(case_name="Real CLIP Smoke Case", case_number=f"CAS-CLIP-{ts}"),
        db=db_session,
    )

    ev_red1 = ingest_evidence_file(
        case_id=case_smoke.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((235, 15, 15), "JPEG")), filename="crimson_a.jpg"),
        db=db_session,
    )
    ev_red2 = ingest_evidence_file(
        case_id=case_smoke.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((220, 20, 20), "WEBP")), filename="crimson_b.webp"),
        db=db_session,
    )
    ev_blue = ingest_evidence_file(
        case_id=case_smoke.id,
        upload_file=UploadFile(file=io.BytesIO(_make_image_bytes((15, 30, 235), "PNG")), filename="cobalt_c.png"),
        db=db_session,
    )

    for ev in (ev_red1, ev_red2, ev_blue):
        res = generate_image_embedding(db=db_session, evidence_id=ev.id)
        assert res["embedding_dimension"] == 512
        assert res["model_version"] == PINNED_CLIP_SHA

    # Text-to-Image with real CLIP text encoder
    t2i = search_images_by_text(
        db=db_session,
        query="a bright blue solid background",
        case_id=case_smoke.id,
        top_k=3,
    )
    assert t2i["total_matches"] == 3
    assert t2i["results"][0]["evidence_id"] == ev_blue.id

    # Image-to-Image with real CLIP visual features
    i2i = search_images_by_image(
        db=db_session,
        evidence_id=ev_red1.id,
        case_id=case_smoke.id,
        top_k=2,
    )
    assert i2i["total_matches"] == 2
    assert i2i["results"][0]["evidence_id"] == ev_red2.id
    assert i2i["results"][0]["similarity_score"] > i2i["results"][1]["similarity_score"]
