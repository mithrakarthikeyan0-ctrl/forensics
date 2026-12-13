"""Comprehensive test suite for Milestone 2E.2.1: Case-Isolated Relationship Candidate Generation."""

from datetime import datetime, timedelta, timezone
import uuid
import numpy as np
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.relationships import (
    generate_relationship_candidates_endpoint,
    list_relationship_candidates_endpoint,
)
from app.core.database import SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.conflict import (
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
    RelationshipCandidate,
)
from app.models.evidence import Evidence
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.temporal import TemporalObservation
from app.schemas.conflict import RelationshipCandidateGenerateRequest
from app.services.claim_extractor import create_manual_claim
from app.services.embedding_service import (
    DEFAULT_EMBEDDING_DIM,
    DEFAULT_MODEL_NAME,
    DEFAULT_MODEL_REVISION,
)
from app.services.image_embedding_service import (
    DEFAULT_CLIP_EMBEDDING_DIM,
    DEFAULT_CLIP_MODEL_NAME,
    DEFAULT_CLIP_MODEL_REVISION,
)
from app.services.relationship_candidate_service import (
    CANDIDATE_GENERATION_METHOD,
    CANDIDATE_GENERATOR_VERSION,
    CandidateGenerationConfig,
    generate_relationship_candidates,
    list_relationship_candidates,
)


@pytest.fixture(scope="module")
def db_session():
    """Initialize isolated test schema and yield SQLAlchemy session."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _new_case(db: Session, name: str) -> Case:
    case = Case(
        case_number=f"CAS-2E21-{uuid.uuid4().hex[:12]}",
        case_name=name,
        description="Milestone 2E.2.1 candidate screening test case",
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def _new_evidence(
    db: Session,
    case: Case,
    filename: str,
    file_type: str = "DOCUMENT",
    mime_type: str = "text/plain",
) -> Evidence:
    digest = uuid.uuid4().hex + uuid.uuid4().hex
    ev = Evidence(
        case_id=case.id,
        original_filename=filename,
        stored_filename=f"{uuid.uuid4().hex}_{filename}",
        file_type=file_type,
        file_size=128,
        mime_type=mime_type,
        sha256_hash=digest[:64],
        source_device="TestFixtureDevice",
        processing_status="completed",
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def _unit_vec(dim: int, primary_idx: int, tilt_idx: int = 1, tilt: float = 0.0) -> np.ndarray:
    arr = np.zeros(dim, dtype=np.float32)
    arr[primary_idx] = 1.0
    if tilt != 0.0:
        arr[tilt_idx] = tilt
    return (arr / np.linalg.norm(arr)).astype(np.float32)


def _add_embedding(
    db: Session,
    evidence: Evidence,
    vec: np.ndarray,
    *,
    modality: str,
    model_name: str,
    model_version: str,
    chunk_index: int = 0,
    chunk_text: str = "synthetic chunk text",
) -> EvidenceEmbedding:
    emb = EvidenceEmbedding(
        evidence_id=evidence.id,
        chunk_index=chunk_index,
        modality=modality,
        model_name=model_name,
        model_version=model_version,
        embedding_dimension=int(vec.shape[0]),
        chunk_text=chunk_text if modality != "image" else None,
        processing_status="completed",
    )
    emb.set_vector(vec)
    db.add(emb)
    db.commit()
    db.refresh(emb)
    return emb


def _add_temporal_obs(
    db: Session,
    evidence: Evidence,
    *,
    raw_ts: str,
    timestamp_type: str = "event_time",
    timezone_status: str = "UTC",
    alignment_status: str = "NORMALIZED",
    timestamp_precision: str = "SECOND",
    utc_dt: datetime | None = None,
    aligned_dt: datetime | None = None,
    uncertainty_seconds: float = 0.5,
) -> TemporalObservation:
    obs = TemporalObservation(
        evidence_id=evidence.id,
        case_id=evidence.case_id,
        record_index=0,
        timestamp_raw=raw_ts,
        timestamp_type=timestamp_type,
        source_field="TEST:timestamp",
        source_identifier="TestClock",
        event_description="Synthetic temporal anchor",
        timezone_original="Z" if timezone_status == "UTC" else None,
        timezone_status=timezone_status,
        timestamp_utc=utc_dt,
        timestamp_precision=timestamp_precision,
        uncertainty_seconds=uncertainty_seconds,
        aligned_timestamp_utc=aligned_dt,
        alignment_status=alignment_status,
        extraction_method="normalized",
        confidence_score=0.95,
    )
    db.add(obs)
    db.commit()
    db.refresh(obs)
    return obs


def test_1_candidate_generation_within_case_and_forensic_invariants(db_session: Session):
    """1. Candidate generation produces SAME_EVIDENCE, SHARED_ENTITY, and MULTIPLE_SIGNALS without creating relationships/conflicts."""
    case = _new_case(db_session, "Within Case Candidate Screening")
    ev1 = _new_evidence(db_session, case, "log_server_a.json", "LOG", "application/json")
    ev2 = _new_evidence(db_session, case, "report_b.txt", "DOCUMENT", "text/plain")

    c1 = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev1.id,
        claim_text="Terminal gateway-07 authenticated badge-991.",
        modality="log_record",
        claim_type="log_event",
        investigator_attribution="Analyst Alpha",
        subject="gateway-07",
        entities_json=["badge-991", "gateway-07"],
        event_reference="vault_door_entry",
    )
    c2 = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev1.id,
        claim_text="Secondary entry on same log notes access code verified.",
        modality="manual",
        claim_type="event_assertion",
        investigator_attribution="Analyst Alpha",
        subject="panel-controller",
        entities_json=["access-panel"],
    )
    c3 = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev2.id,
        claim_text="Witness report mentions badge-991 at vault door.",
        modality="document",
        claim_type="entity_attribute",
        investigator_attribution="Analyst Alpha",
        subject="badge-991",
        entities_json=["badge-991"],
        event_reference="vault_door_entry",
        analyst_assessed_reliability=0.72,
    )

    pre_rels = db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count()
    pre_conflicts = db_session.query(ConflictAssessment).filter_by(case_id=case.id).count()

    res = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert res["case_id"] == case.id
    assert res["evaluated_claims_count"] == 3
    assert res["generation_method"] == CANDIDATE_GENERATION_METHOD
    assert res["generator_version"] == CANDIDATE_GENERATOR_VERSION
    assert res["total_selected_candidates"] == 2

    by_pair = {(c.canonical_claim_a_id, c.canonical_claim_b_id): c for c in res["candidates"]}
    pair_12 = by_pair[(min(c1.id, c2.id), max(c1.id, c2.id))]
    pair_13 = by_pair[(min(c1.id, c3.id), max(c1.id, c3.id))]

    assert pair_12.candidate_category == "SAME_EVIDENCE"
    assert pair_12.retrieval_signals == ["SAME_EVIDENCE"]
    assert pair_12.candidate_status == "PENDING_SCREENING"
    assert pair_12.evidence_a_id == ev1.id and pair_12.evidence_b_id == ev1.id

    assert pair_13.candidate_category == "SHARED_ENTITY"
    assert pair_13.retrieval_signals == ["SHARED_ENTITY"]
    assert pair_13.evidence_a_id == ev1.id and pair_13.evidence_b_id == ev2.id
    assert "retrieval screening" in pair_13.selection_explanation.lower()
    assert len(pair_13.limitations_and_gaps) >= 1

    # Verify historical claims, analyst reliability, verification_status, relationships, and conflicts remain untouched
    db_session.refresh(c1)
    db_session.refresh(c3)
    assert c1.verification_status == "UNVERIFIED"
    assert c3.analyst_assessed_reliability == pytest.approx(0.72)
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count() == pre_rels
    assert db_session.query(ConflictAssessment).filter_by(case_id=case.id).count() == pre_conflicts


def test_2_strict_rejection_of_cross_case_pairs_service_orm_and_sql(db_session: Session):
    """2. Claims across distinct cases with identical tokens/embeddings/timestamps never match; ORM & raw SQL inserts abort."""
    case_a = _new_case(db_session, "Case Alpha Isolation")
    case_b = _new_case(db_session, "Case Beta Isolation")
    ev_a = _new_evidence(db_session, case_a, "alpha.txt")
    ev_b = _new_evidence(db_session, case_b, "beta.txt")

    shared_ts = datetime(2025, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    obs_a = _add_temporal_obs(db_session, ev_a, raw_ts="2025-06-01T10:00:00Z", utc_dt=shared_ts, aligned_dt=shared_ts)
    obs_b = _add_temporal_obs(db_session, ev_b, raw_ts="2025-06-01T10:00:00Z", utc_dt=shared_ts, aligned_dt=shared_ts)

    vec = _unit_vec(DEFAULT_EMBEDDING_DIM, 4)
    _add_embedding(
        db_session, ev_a, vec, modality="document",
        model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_b, vec, modality="document",
        model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )

    c_a = create_manual_claim(
        db=db_session, case_id=case_a.id, evidence_id=ev_a.id,
        claim_text="Identical entity token_cross_iso observed.",
        modality="document", claim_type="event_assertion",
        investigator_attribution="Tester",
        entities_json=["token_cross_iso"], event_reference="shared_evt_iso",
        temporal_observation_id=obs_a.id, temporal_start_utc=shared_ts, temporal_end_utc=shared_ts,
    )
    c_b = create_manual_claim(
        db=db_session, case_id=case_b.id, evidence_id=ev_b.id,
        claim_text="Identical entity token_cross_iso observed.",
        modality="document", claim_type="event_assertion",
        investigator_attribution="Tester",
        entities_json=["token_cross_iso"], event_reference="shared_evt_iso",
        temporal_observation_id=obs_b.id, temporal_start_utc=shared_ts, temporal_end_utc=shared_ts,
    )

    res_a = generate_relationship_candidates(db=db_session, case_id=case_a.id)
    res_b = generate_relationship_candidates(db=db_session, case_id=case_b.id)
    assert res_a["total_selected_candidates"] == 0
    assert res_b["total_selected_candidates"] == 0

    # ORM-level cross-case insert must abort
    bad_orm = RelationshipCandidate(
        case_id=case_a.id,
        source_claim_id=c_a.id,
        target_claim_id=c_b.id,
        canonical_claim_a_id=min(c_a.id, c_b.id),
        canonical_claim_b_id=max(c_a.id, c_b.id),
        evidence_a_id=ev_a.id if c_a.id < c_b.id else ev_b.id,
        evidence_b_id=ev_b.id if c_a.id < c_b.id else ev_a.id,
        candidate_category="SHARED_ENTITY",
        candidate_status="PENDING_SCREENING",
        retrieval_signals=["SHARED_ENTITY"],
        similarity_scores={},
        temporal_compatibility={},
        priority_score=0.5,
        generation_method="test",
        generator_version="v1",
        selection_explanation="cross-case attempt",
        limitations_and_gaps=[],
    )
    db_session.add(bad_orm)
    with pytest.raises(ValueError, match="Cross-case candidate forbidden"):
        db_session.flush()
    db_session.rollback()

    # Raw SQL direct insert bypassing ORM listeners must abort via FK/triggers
    a_id, b_id = min(c_a.id, c_b.id), max(c_a.id, c_b.id)
    ev_low = ev_a.id if c_a.id < c_b.id else ev_b.id
    ev_high = ev_b.id if c_a.id < c_b.id else ev_a.id
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO relationship_candidates (
                    case_id, source_claim_id, target_claim_id,
                    canonical_claim_a_id, canonical_claim_b_id,
                    evidence_a_id, evidence_b_id,
                    candidate_category, candidate_status,
                    retrieval_signals, similarity_scores, temporal_compatibility,
                    priority_score, generation_method, generator_version,
                    generated_at, updated_at, selection_explanation, limitations_and_gaps
                ) VALUES (
                    :cid, :s_id, :t_id, :a_id, :b_id, :ev_a, :ev_b,
                    'SHARED_ENTITY', 'PENDING_SCREENING', '["SHARED_ENTITY"]', '{}', '{}',
                    0.5, 'raw_sql', 'v1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'bypass', '[]'
                )
                """
            ),
            {
                "cid": case_a.id,
                "s_id": c_a.id,
                "t_id": c_b.id,
                "a_id": a_id,
                "b_id": b_id,
                "ev_a": ev_low,
                "ev_b": ev_high,
            },
        )
        db_session.flush()
    db_session.rollback()


def test_3_and_4_no_self_pairs_and_duplicate_pair_suppression(db_session: Session):
    """3 & 4. No self-pairs; unordered canonical pair A-B / B-A deduplication enforced at service, ORM, and SQL levels."""
    case = _new_case(db_session, "Self & Canonical Pair Guard")
    ev = _new_evidence(db_session, case, "single.log", "LOG", "text/plain")
    c1 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev.id,
        claim_text="First assertion on single evidence.",
        modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst", entities_json=["shared_dev_X"],
    )
    c2 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev.id,
        claim_text="Second assertion on single evidence.",
        modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst", entities_json=["shared_dev_X"],
    )

    res = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert res["total_selected_candidates"] == 1
    cand = res["candidates"][0]
    assert cand.source_claim_id != cand.target_claim_id
    assert cand.canonical_claim_a_id == min(c1.id, c2.id)
    assert cand.canonical_claim_b_id == max(c1.id, c2.id)
    assert cand.candidate_category == "MULTIPLE_SIGNALS"
    assert sorted(cand.retrieval_signals) == ["SAME_EVIDENCE", "SHARED_ENTITY"]

    # Self-pair rejected by ORM
    bad_self = RelationshipCandidate(
        case_id=case.id,
        source_claim_id=c1.id,
        target_claim_id=c1.id,
        canonical_claim_a_id=c1.id,
        canonical_claim_b_id=c1.id,
        evidence_a_id=ev.id,
        evidence_b_id=ev.id,
        candidate_category="SAME_EVIDENCE",
        candidate_status="PENDING_SCREENING",
        retrieval_signals=["SAME_EVIDENCE"],
        similarity_scores={},
        temporal_compatibility={},
        priority_score=0.2,
        generation_method="test",
        generator_version="v1",
        selection_explanation="self attempt",
        limitations_and_gaps=[],
    )
    db_session.add(bad_self)
    with pytest.raises(ValueError, match="Self-candidates are forbidden"):
        db_session.flush()
    db_session.rollback()

    # Reversed duplicate B-A rejected by uq_rel_candidate_pair
    reversed_dup = RelationshipCandidate(
        case_id=case.id,
        source_claim_id=c2.id,
        target_claim_id=c1.id,
        canonical_claim_a_id=min(c1.id, c2.id),
        canonical_claim_b_id=max(c1.id, c2.id),
        evidence_a_id=ev.id,
        evidence_b_id=ev.id,
        candidate_category="SAME_EVIDENCE",
        candidate_status="PENDING_SCREENING",
        retrieval_signals=["SAME_EVIDENCE"],
        similarity_scores={},
        temporal_compatibility={},
        priority_score=0.2,
        generation_method="test",
        generator_version="v1",
        selection_explanation="dup attempt",
        limitations_and_gaps=[],
    )
    db_session.add(reversed_dup)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_5_deterministic_ordering_across_runs_and_api(db_session: Session):
    """5. Candidate ordering (-priority_score, canonical_claim_a_id, canonical_claim_b_id) is deterministic."""
    case = _new_case(db_session, "Deterministic Ordering Case")
    ev1 = _new_evidence(db_session, case, "doc1.txt")
    ev2 = _new_evidence(db_session, case, "doc2.txt")
    ev3 = _new_evidence(db_session, case, "doc3.txt")

    t0 = datetime(2025, 7, 1, 12, 0, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(db_session, ev1, raw_ts="2025-07-01T12:00:00Z", utc_dt=t0, aligned_dt=t0)
    obs2 = _add_temporal_obs(db_session, ev2, raw_ts="2025-07-01T12:00:05Z", utc_dt=t0 + timedelta(seconds=5), aligned_dt=t0 + timedelta(seconds=5))

    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev1.id,
        claim_text="Claim A with shared entity & temporal match.",
        modality="document", claim_type="event_assertion", investigator_attribution="Tester",
        entities_json=["ent_common"], temporal_observation_id=obs1.id,
        temporal_start_utc=t0, temporal_end_utc=t0,
    )
    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev2.id,
        claim_text="Claim B with shared entity & temporal match.",
        modality="document", claim_type="event_assertion", investigator_attribution="Tester",
        entities_json=["ent_common"], temporal_observation_id=obs2.id,
        temporal_start_utc=t0 + timedelta(seconds=5), temporal_end_utc=t0 + timedelta(seconds=5),
    )
    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev3.id,
        claim_text="Claim C with shared entity only.",
        modality="document", claim_type="event_assertion", investigator_attribution="Tester",
        entities_json=["ent_common"],
    )

    d1 = generate_relationship_candidates_endpoint(case_id=case.id, payload=None, db=db_session)
    order_1 = [(c.canonical_claim_a_id, c.canonical_claim_b_id, c.priority_score) for c in d1.candidates]

    d2 = list_relationship_candidates_endpoint(case_id=case.id, db=db_session)
    order_2 = [(c.canonical_claim_a_id, c.canonical_claim_b_id, c.priority_score) for c in d2.items]

    assert order_1 == order_2
    assert d1.candidates[0].candidate_category == "MULTIPLE_SIGNALS"
    assert order_1[0][2] >= order_1[-1][2]


def test_6_missing_embeddings_graceful_handling(db_session: Session):
    """6. Cases lacking MiniLM or CLIP embeddings succeed cleanly using available signals without loading ML weights."""
    case = _new_case(db_session, "Missing Embeddings Case")
    ev1 = _new_evidence(db_session, case, "no_emb_1.pdf", "DOCUMENT", "application/pdf")
    ev2 = _new_evidence(db_session, case, "no_emb_2.jpg", "IMAGE", "image/jpeg")

    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev1.id,
        claim_text="PDF claim without embeddings.",
        modality="document", claim_type="event_assertion", investigator_attribution="Analyst",
        entities_json=["device-missing-emb"],
    )
    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev2.id,
        claim_text="Image claim without embeddings.",
        modality="image_visual", claim_type="event_assertion", investigator_attribution="Analyst",
        entities_json=["device-missing-emb"],
    )

    res = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert res["total_selected_candidates"] == 1
    assert res["candidates"][0].candidate_category == "SHARED_ENTITY"
    assert res["candidates"][0].similarity_scores == {}


def test_7_incompatible_model_revisions_and_vector_space_isolation(db_session: Session):
    """7. Incompatible revisions/dimensions are excluded from MiniLM & CLIP comparison, and spaces stay strictly disjoint."""
    case = _new_case(db_session, "Incompatible Revisions Case")
    ev_t1 = _new_evidence(db_session, case, "t1.txt")
    ev_t2 = _new_evidence(db_session, case, "t2.txt")
    ev_t3_dim = _new_evidence(db_session, case, "t3_wrong_dim.txt")
    ev_i1 = _new_evidence(db_session, case, "i1.png", "IMAGE", "image/png")
    ev_i2 = _new_evidence(db_session, case, "i2.png", "IMAGE", "image/png")

    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t1.id,
        claim_text="Text 1 pinned revision.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t2.id,
        claim_text="Text 2 unpinned main revision.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t3_dim.id,
        claim_text="Text 3 incompatible 768 dim.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_i1.id,
        claim_text="Image 1 pinned CLIP rev.", modality="image_visual", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_i2.id,
        claim_text="Image 2 legacy CLIP rev.", modality="image_visual", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )

    vec_384 = _unit_vec(DEFAULT_EMBEDDING_DIM, 0)
    vec_768 = _unit_vec(768, 0)
    vec_512 = _unit_vec(DEFAULT_CLIP_EMBEDDING_DIM, 0)

    _add_embedding(
        db_session, ev_t1, vec_384, modality="document",
        model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_t2, vec_384, modality="document",
        model_name=DEFAULT_MODEL_NAME, model_version="main",
    )
    _add_embedding(
        db_session, ev_t3_dim, vec_768, modality="document",
        model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_i1, vec_512, modality="image",
        model_name=DEFAULT_CLIP_MODEL_NAME, model_version=DEFAULT_CLIP_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_i2, vec_512, modality="image",
        model_name=DEFAULT_CLIP_MODEL_NAME, model_version="legacy-clip-rev",
    )

    res = generate_relationship_candidates(
        db=db_session,
        case_id=case.id,
        config=CandidateGenerationConfig(
            include_same_evidence=False,
            include_shared_entity=False,
            include_temporal_proximity=False,
            text_similarity_threshold=0.5,
            visual_similarity_threshold=0.5,
        ),
    )
    assert res["total_selected_candidates"] == 0
    assert res["telemetry"]["incompatible_text_embeddings_skipped"] == 2
    assert res["telemetry"]["incompatible_visual_embeddings_skipped"] == 1
    assert any("incompatible model/revision/dimension" in msg for msg in res["limitations"])


def test_8_and_9_text_and_visual_similarity_retrieval(db_session: Session):
    """8 & 9. Compatible MiniLM (384d) and CLIP (512d) vectors retrieve candidates above threshold while suppressing dissimilar pairs."""
    case = _new_case(db_session, "Text and Visual Retrieval Case")
    ev_t1 = _new_evidence(db_session, case, "note_a.txt")
    ev_t2 = _new_evidence(db_session, case, "note_b.txt")
    ev_t3 = _new_evidence(db_session, case, "note_far.txt")
    ev_i1 = _new_evidence(db_session, case, "cam_a.jpg", "IMAGE", "image/jpeg")
    ev_i2 = _new_evidence(db_session, case, "cam_b.jpg", "IMAGE", "image/jpeg")

    ct1 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t1.id,
        claim_text="Text note A observation.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    ct2 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t2.id,
        claim_text="Text note B observation.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_t3.id,
        claim_text="Unrelated text note C.", modality="document", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    ci1 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_i1.id,
        claim_text="Visual scene A capture.", modality="image_visual", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )
    ci2 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev_i2.id,
        claim_text="Visual scene B capture.", modality="image_visual", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )

    _add_embedding(
        db_session, ev_t1, _unit_vec(DEFAULT_EMBEDDING_DIM, 0, 1, 0.1),
        modality="document", model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_t2, _unit_vec(DEFAULT_EMBEDDING_DIM, 0, 1, 0.15),
        modality="document", model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_t3, _unit_vec(DEFAULT_EMBEDDING_DIM, 50),
        modality="document", model_name=DEFAULT_MODEL_NAME, model_version=DEFAULT_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_i1, _unit_vec(DEFAULT_CLIP_EMBEDDING_DIM, 3, 4, 0.05),
        modality="image", model_name=DEFAULT_CLIP_MODEL_NAME, model_version=DEFAULT_CLIP_MODEL_REVISION,
    )
    _add_embedding(
        db_session, ev_i2, _unit_vec(DEFAULT_CLIP_EMBEDDING_DIM, 3, 4, 0.12),
        modality="image", model_name=DEFAULT_CLIP_MODEL_NAME, model_version=DEFAULT_CLIP_MODEL_REVISION,
    )

    res = generate_relationship_candidates(
        db=db_session,
        case_id=case.id,
        config=CandidateGenerationConfig(
            include_same_evidence=False,
            include_shared_entity=False,
            include_temporal_proximity=False,
            text_similarity_threshold=0.80,
            visual_similarity_threshold=0.80,
        ),
    )
    assert res["total_selected_candidates"] == 2
    by_cat = {c.candidate_category: c for c in res["candidates"]}
    assert "TEXT_SIMILARITY" in by_cat
    assert "VISUAL_SIMILARITY" in by_cat

    text_cand = by_cat["TEXT_SIMILARITY"]
    assert {text_cand.canonical_claim_a_id, text_cand.canonical_claim_b_id} == {ct1.id, ct2.id}
    assert text_cand.similarity_scores["text_cosine"] > 0.9
    assert "visual_cosine" not in text_cand.similarity_scores

    vis_cand = by_cat["VISUAL_SIMILARITY"]
    assert {vis_cand.canonical_claim_a_id, vis_cand.canonical_claim_b_id} == {ci1.id, ci2.id}
    assert vis_cand.similarity_scores["visual_cosine"] > 0.9
    assert "text_cosine" not in vis_cand.similarity_scores


def test_10_and_11_temporal_proximity_and_unknown_timestamp_suppression(db_session: Session):
    """10 & 11. Resolved nearby intervals match via TEMPORAL_PROXIMITY; unknown/ambiguous/far timestamps are suppressed."""
    case = _new_case(db_session, "Temporal Screening & Unknown Suppression")
    ev1 = _new_evidence(db_session, case, "ev1.log", "LOG", "text/plain")
    ev2 = _new_evidence(db_session, case, "ev2.jpg", "IMAGE", "image/jpeg")
    ev3 = _new_evidence(db_session, case, "ev3_unknown_tz.log", "LOG", "text/plain")
    ev4 = _new_evidence(db_session, case, "ev4_far.log", "LOG", "text/plain")

    base_dt = datetime(2025, 8, 15, 14, 0, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(
        db_session, ev1, raw_ts="2025-08-15T14:00:00Z", timestamp_type="event_time",
        timezone_status="UTC", alignment_status="ALIGNED", utc_dt=base_dt, aligned_dt=base_dt, uncertainty_seconds=2.0,
    )
    obs2 = _add_temporal_obs(
        db_session, ev2, raw_ts="2025-08-15T14:01:30Z", timestamp_type="capture_time",
        timezone_status="KNOWN_OFFSET", alignment_status="NORMALIZED",
        utc_dt=base_dt + timedelta(seconds=90), aligned_dt=base_dt + timedelta(seconds=90), uncertainty_seconds=1.0,
    )
    # Unknown/ambiguous timezone must NEVER trigger temporal proximity even if raw or utc_dt looks close
    obs_unknown = _add_temporal_obs(
        db_session, ev3, raw_ts="2025-08-15 14:00:10", timestamp_type="event_time",
        timezone_status="UNKNOWN", alignment_status="TIMEZONE_UNKNOWN",
        utc_dt=None, aligned_dt=None, uncertainty_seconds=0.5,
    )
    obs_far = _add_temporal_obs(
        db_session, ev4, raw_ts="2025-08-16T18:00:00Z", timestamp_type="event_time",
        timezone_status="UTC", alignment_status="NORMALIZED",
        utc_dt=base_dt + timedelta(hours=28), aligned_dt=base_dt + timedelta(hours=28), uncertainty_seconds=0.5,
    )

    c1 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev1.id,
        claim_text="Log event near 14:00 UTC.", modality="log_record", claim_type="temporal_assertion",
        investigator_attribution="Analyst", temporal_observation_id=obs1.id,
        temporal_start_utc=base_dt, temporal_end_utc=base_dt,
    )
    c2 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev2.id,
        claim_text="Camera shutter near 14:01:30 UTC.", modality="image_metadata", claim_type="temporal_assertion",
        investigator_attribution="Analyst", temporal_observation_id=obs2.id,
        temporal_start_utc=base_dt + timedelta(seconds=90), temporal_end_utc=base_dt + timedelta(seconds=90),
    )
    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev3.id,
        claim_text="Ambiguous local time 14:00:10 without timezone.", modality="log_record", claim_type="temporal_assertion",
        investigator_attribution="Analyst", temporal_observation_id=obs_unknown.id,
    )
    _ = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev4.id,
        claim_text="Next day log event.", modality="log_record", claim_type="temporal_assertion",
        investigator_attribution="Analyst", temporal_observation_id=obs_far.id,
        temporal_start_utc=base_dt + timedelta(hours=28), temporal_end_utc=base_dt + timedelta(hours=28),
    )

    res = generate_relationship_candidates(
        db=db_session,
        case_id=case.id,
        config=CandidateGenerationConfig(
            include_same_evidence=False,
            include_shared_entity=False,
            temporal_window_seconds=300.0,
        ),
    )
    assert res["total_selected_candidates"] == 1
    assert res["telemetry"]["suppressed_unknown_temporal_claims"] == 1
    cand = res["candidates"][0]
    assert {cand.canonical_claim_a_id, cand.canonical_claim_b_id} == {c1.id, c2.id}
    assert cand.candidate_category == "TEMPORAL_PROXIMITY"
    assert cand.temporal_compatibility["compatible_timestamp_types"] is True
    assert cand.temporal_compatibility["edge_gap_seconds"] == pytest.approx(87.0, abs=0.1)


def test_12_and_13_large_candidate_topk_limits_and_empty_case(db_session: Session):
    """12 & 13. Large candidate fan-out respects max_candidates & top_k_per_signal; empty cases return 0 safely."""
    empty_case = _new_case(db_session, "Empty Case 2E21")
    r_empty = generate_relationship_candidates_endpoint(case_id=empty_case.id, payload=None, db=db_session)
    assert r_empty.evaluated_claims_count == 0
    assert r_empty.total_selected_candidates == 0
    assert r_empty.candidates == []

    large_case = _new_case(db_session, "Large Candidate Top-K Case")
    for idx in range(25):
        ev = _new_evidence(db_session, large_case, f"item_{idx}.txt")
        create_manual_claim(
            db=db_session,
            case_id=large_case.id,
            evidence_id=ev.id,
            claim_text=f"Claim {idx} referencing cluster badge-cluster-key.",
            modality="document",
            claim_type="entity_attribute",
            investigator_attribution="Analyst",
            entities_json=["badge-cluster-key"],
        )

    body = generate_relationship_candidates_endpoint(
        case_id=large_case.id,
        payload=RelationshipCandidateGenerateRequest(max_candidates=12, top_k_per_signal=5),
        db=db_session,
    )
    assert body.evaluated_claims_count == 25
    assert body.total_selected_candidates == 12
    assert len(body.candidates) == 12
    assert body.telemetry["truncated_pairs_count"] == (25 * 24 // 2) - 12


def test_14_and_15_superseded_claims_and_repeated_requests_idempotency(db_session: Session):
    """14 & 15. Superseded claims are excluded from active screening, obsolete pairs mark SUPERSEDED_CLAIM_PAIR, and repeated runs are idempotent."""
    case = _new_case(db_session, "Supersession & Idempotency Case")
    ev1 = _new_evidence(db_session, case, "ev1.txt")
    ev2 = _new_evidence(db_session, case, "ev2.txt")

    c1_old = EvidenceClaim(
        case_id=case.id,
        evidence_id=ev1.id,
        claim_origin="machine_extracted",
        modality="document_metadata",
        claim_type="document_attribute",
        claim_text="Document lists author 'Old Author'.",
        subject="Old Author",
        entities_json=["shared-case-token"],
        source_field="PDF:author",
        source_location_key="0",
        source_location={},
        extraction_method="rule_doc_v1",
        extractor_version="v1",
        extraction_confidence=0.85,
        verification_status="UNVERIFIED",
        is_superseded=False,
    )
    c2 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev2.id,
        claim_text="Manual note referencing shared-case-token.",
        modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst", entities_json=["shared-case-token"],
    )
    db_session.add(c1_old)
    db_session.commit()
    db_session.refresh(c1_old)

    first_run = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert first_run["newly_created_candidates"] == 1

    # Repeated identical run is strictly idempotent with zero duplicate records
    second_run = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert second_run["newly_created_candidates"] == 0
    assert second_run["updated_existing_candidates"] == 0
    assert second_run["preserved_existing_candidates"] == 1
    assert db_session.query(RelationshipCandidate).filter_by(case_id=case.id).count() == 1

    # Now supersede c1_old with c1_new
    c1_new = EvidenceClaim(
        case_id=case.id,
        evidence_id=ev1.id,
        claim_origin="machine_extracted",
        modality="document_metadata",
        claim_type="document_attribute",
        claim_text="Document lists author 'Corrected Author'.",
        subject="Corrected Author",
        entities_json=["shared-case-token"],
        source_field="PDF:author",
        source_location_key="0",
        source_location={},
        extraction_method="rule_doc_v2",
        extractor_version="v2",
        extraction_confidence=0.90,
        verification_status="UNVERIFIED",
        is_superseded=False,
    )
    db_session.add(c1_new)
    db_session.flush()
    c1_old.is_superseded = True
    c1_old.superseded_by_claim_id = c1_new.id
    db_session.commit()

    third_run = generate_relationship_candidates(db=db_session, case_id=case.id)
    assert third_run["superseded_claims_skipped"] == 1
    assert third_run["superseded_candidates_marked"] == 1
    assert third_run["newly_created_candidates"] == 1

    # Old candidate stays preserved as SUPERSEDED_CLAIM_PAIR; default list omits superseded pairs unless requested
    active_list = list_relationship_candidates(db=db_session, case_id=case.id)
    assert active_list["total"] == 1
    assert {active_list["items"][0].canonical_claim_a_id, active_list["items"][0].canonical_claim_b_id} == {
        c2.id,
        c1_new.id,
    }
    all_list = list_relationship_candidates(
        db=db_session, case_id=case.id, include_superseded_pairs=True
    )
    assert all_list["total"] == 2
    statuses = {row.candidate_status for row in all_list["items"]}
    assert statuses == {"PENDING_SCREENING", "SUPERSEDED_CLAIM_PAIR"}


def test_16_api_pagination_filters_and_case_404_isolation(db_session: Session):
    """16. API GET/POST routes enforce case ownership, pagination bounds, filters, and SQLite guard integrity."""
    case_1 = _new_case(db_session, "API Pagination Case 1")
    case_2 = _new_case(db_session, "API Other Case 2")
    ev1 = _new_evidence(db_session, case_1, "a.txt")
    ev2 = _new_evidence(db_session, case_2, "other.txt")

    c1 = create_manual_claim(
        db=db_session, case_id=case_1.id, evidence_id=ev1.id,
        claim_text="Claim 1.", modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst", entities_json=["tok"],
    )
    c2 = create_manual_claim(
        db=db_session, case_id=case_1.id, evidence_id=ev1.id,
        claim_text="Claim 2.", modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst", entities_json=["tok"],
    )
    c_other = create_manual_claim(
        db=db_session, case_id=case_2.id, evidence_id=ev2.id,
        claim_text="Other case claim.", modality="manual", claim_type="event_assertion",
        investigator_attribution="Analyst",
    )

    # Verify both /api and /api/v1 OpenAPI route mounts
    paths = app.openapi()["paths"]
    for prefix in ("/api", "/api/v1"):
        gen_path = f"{prefix}/cases/{{case_id}}/relationships/candidates/generate"
        list_path = f"{prefix}/cases/{{case_id}}/relationships/candidates"
        assert gen_path in paths and "post" in paths[gen_path]
        assert list_path in paths and "get" in paths[list_path]

    with pytest.raises(HTTPException) as exc_404_gen:
        generate_relationship_candidates_endpoint(case_id=99999999, payload=None, db=db_session)
    assert exc_404_gen.value.status_code == 404

    with pytest.raises(HTTPException) as exc_404_list:
        list_relationship_candidates_endpoint(case_id=99999999, db=db_session)
    assert exc_404_list.value.status_code == 404

    gen_resp = generate_relationship_candidates_endpoint(case_id=case_1.id, payload=None, db=db_session)
    assert gen_resp.total_selected_candidates == 1

    # Cross-case evidence_id or claim_id filter must reject with 404
    with pytest.raises(HTTPException) as exc_ev_cross:
        list_relationship_candidates_endpoint(case_id=case_1.id, evidence_id=ev2.id, db=db_session)
    assert exc_ev_cross.value.status_code == 404

    with pytest.raises(HTTPException) as exc_claim_cross:
        list_relationship_candidates_endpoint(case_id=case_1.id, claim_id=c_other.id, db=db_session)
    assert exc_claim_cross.value.status_code == 404

    with pytest.raises(HTTPException) as exc_lim:
        list_relationship_candidates_endpoint(case_id=case_1.id, limit=500, db=db_session)
    assert exc_lim.value.status_code == 422

    payload = list_relationship_candidates_endpoint(
        case_id=case_1.id,
        claim_id=c1.id,
        candidate_category="MULTIPLE_SIGNALS",
        skip=0,
        limit=10,
        db=db_session,
    )
    assert payload.total == 1
    assert payload.items[0].canonical_claim_a_id == min(c1.id, c2.id)
    assert payload.items[0].canonical_claim_b_id == max(c1.id, c2.id)
    assert payload.disclaimer
