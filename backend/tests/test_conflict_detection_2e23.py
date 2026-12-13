"""Comprehensive regression, adversarial, integrity, migration, and benchmark tests for Milestone 2E.2.3."""

from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3
import time
import tracemalloc
import uuid
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.conflicts import (
    analyze_case_conflicts_endpoint,
    get_case_conflict_detail_endpoint,
    list_case_conflicts_endpoint,
)
from app.core.database import SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.conflict import (
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
    RelationshipVerification,
    install_sqlite_conflict_guards,
    migrate_legacy_conflict_assessments_sqlite,
)
from app.models.evidence import Evidence
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.schemas.conflict import ConflictAnalyzeRequest
from app.services.claim_extractor import create_manual_claim, verify_claim
from app.services.conflict_detection_service import (
    DETECTION_METHOD,
    ConflictDetectionConfig,
    analyze_case_conflicts,
    get_case_conflict_detail,
    list_case_conflicts,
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
        case_number=f"CAS-2E23-{uuid.uuid4().hex[:12]}",
        case_name=name,
        description="Milestone 2E.2.3 conflict detection test case",
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def _new_evidence(
    db: Session,
    case: Case,
    *,
    filename: str,
    file_type: str = "DOCUMENT",
    mime_type: str = "text/plain",
    source_device: str | None = "Device-Alpha",
    integrity_status: str = "verified",
    transformations: list[dict] | None = None,
    create_provenance: bool = True,
) -> Evidence:
    digest = hashlib.sha256(f"{case.id}:{filename}:{uuid.uuid4().hex}".encode()).hexdigest()
    ev = Evidence(
        case_id=case.id,
        original_filename=filename,
        stored_filename=f"{uuid.uuid4().hex}_{filename}",
        file_type=file_type,
        file_size=512,
        mime_type=mime_type,
        sha256_hash=digest,
        source_device=source_device,
        extracted_metadata={},
        processing_status="completed",
    )
    db.add(ev)
    db.flush()
    if create_provenance:
        db.add(
            Provenance(
                evidence_id=ev.id,
                acquisition_method="forensic_export",
                source_description=f"Test asset {filename}",
                transformation_history=transformations or [],
                integrity_status=integrity_status,
            )
        )
    db.commit()
    db.refresh(ev)
    return ev


def _new_obs(
    db: Session,
    case: Case,
    ev: Evidence,
    *,
    timestamp_raw: str,
    timestamp_type: str = "EXIF_CAPTURE",
    source_field: str = "EXIF:DateTimeOriginal",
    timezone_status: str = "EXPLICIT",
    timestamp_utc: datetime | None = None,
    aligned_timestamp_utc: datetime | None = None,
    alignment_status: str = "ALIGNED",
    timestamp_precision: str = "SECOND",
    uncertainty_seconds: float | None = 1.0,
    clock_offset_seconds: float | None = None,
) -> TemporalObservation:
    obs = TemporalObservation(
        case_id=case.id,
        evidence_id=ev.id,
        record_index=0,
        timestamp_raw=timestamp_raw,
        timestamp_type=timestamp_type,
        source_field=source_field,
        source_identifier=ev.source_device,
        timezone_status=timezone_status,
        timestamp_utc=timestamp_utc,
        timestamp_precision=timestamp_precision,
        clock_offset_seconds=clock_offset_seconds,
        uncertainty_seconds=uncertainty_seconds,
        aligned_timestamp_utc=aligned_timestamp_utc,
        alignment_status=alignment_status,
        extraction_method="normalized",
        confidence_score=1.0,
    )
    db.add(obs)
    db.commit()
    db.refresh(obs)
    return obs


def _new_claim(
    db: Session,
    case: Case,
    ev: Evidence,
    *,
    claim_text: str,
    modality: str = "document",
    claim_type: str = "entity_attribute",
    claim_origin: str = "machine_extracted",
    subject: str | None = "subject_1",
    predicate: str | None = "location",
    object_value: str | None = "Room 101",
    polarity: str = "affirmative",
    event_reference: str | None = "event_alpha",
    entities: list | None = None,
    obs: TemporalObservation | None = None,
    temporal_start_utc: datetime | None = None,
    temporal_uncertainty_seconds: float | None = None,
    source_field: str = "content",
    extraction_method: str = "deterministic_parser",
    extraction_confidence: float | None = 0.92,
    verification_status: str = "UNVERIFIED",
    is_superseded: bool = False,
) -> EvidenceClaim:
    c = EvidenceClaim(
        case_id=case.id,
        evidence_id=ev.id,
        temporal_observation_id=obs.id if obs else None,
        claim_origin=claim_origin,
        modality=modality,
        claim_type=claim_type,
        claim_text=claim_text,
        subject=subject,
        predicate=predicate,
        object_value=object_value,
        polarity=polarity,
        event_reference=event_reference,
        entities_json=entities or [],
        temporal_start_utc=temporal_start_utc,
        temporal_uncertainty_seconds=temporal_uncertainty_seconds,
        source_field=source_field,
        source_location_key=f"key_{uuid.uuid4().hex[:10]}",
        source_location={"field": source_field},
        extraction_method=extraction_method,
        extractor_version="claim_ext_v1",
        extraction_confidence=extraction_confidence,
        verification_status=verification_status,
        is_superseded=is_superseded,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _new_rel(
    db: Session,
    case: Case,
    c1: EvidenceClaim,
    c2: EvidenceClaim,
    *,
    relationship_type: str = "SAME_EVENT",
    link_status: str = "RELATED",
    review_status: str = "CONFIRMED",
    supporting_signals: dict | None = None,
) -> EvidenceRelationship:
    ca, cb = (c1, c2) if c1.id < c2.id else (c2, c1)
    rel = EvidenceRelationship(
        case_id=case.id,
        source_claim_id=c1.id,
        target_claim_id=c2.id,
        canonical_claim_a_id=ca.id,
        canonical_claim_b_id=cb.id,
        evidence_a_id=ca.evidence_id,
        evidence_b_id=cb.evidence_id,
        relationship_type=relationship_type,
        link_status=link_status,
        matching_rationale="Verified relationship fixture",
        supporting_signals=supporting_signals or {},
        relationship_confidence=1.0,
        review_status=review_status,
    )
    db.add(rel)
    db.commit()
    db.refresh(rel)
    return rel


# ---------------------------------------------------------------------------
# Tests 1 - 7: Temporal Inconsistency & Suppressions
# ---------------------------------------------------------------------------

def test_01_true_temporal_inconsistency_detected(db_session: Session):
    case = _new_case(db_session, "Temporal Contradiction")
    ev1 = _new_evidence(db_session, case, filename="cam1.jpg", file_type="IMAGE", source_device="Cam-1")
    ev2 = _new_evidence(db_session, case, filename="log1.csv", file_type="LOG", source_device="DoorCtrl-1")

    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 11, 30, 0, tzinfo=timezone.utc)
    obs1 = _new_obs(db_session, case, ev1, timestamp_raw=t1.isoformat(), timestamp_utc=t1, aligned_timestamp_utc=t1, uncertainty_seconds=2.0)
    obs2 = _new_obs(db_session, case, ev2, timestamp_raw=t2.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t2, aligned_timestamp_utc=t2, uncertainty_seconds=1.0)

    c1 = _new_claim(db_session, case, ev1, claim_text="Camera photo of entry", modality="image", obs=obs1, temporal_start_utc=t1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Access log of same entry", modality="log", obs=obs2, temporal_start_utc=t2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id)
    assert res["detected_count"] == 1
    temporal = next(a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY")
    assert temporal.decision_state == "DETECTED"
    assert temporal.is_conflict is True
    assert temporal.severity == "CRITICAL"
    assert temporal.temporal_delta_seconds == pytest.approx(5400.0)
    assert temporal.combined_uncertainty_seconds == pytest.approx(3.0)
    assert temporal.observed_values["raw_a"] == t1.isoformat()
    assert temporal.observed_values["raw_b"] == t2.isoformat()


def test_02_clock_offset_resolution_prevents_false_conflict(db_session: Session):
    case = _new_case(db_session, "Clock Offset Resolved")
    ev1 = _new_evidence(db_session, case, filename="skewed.jpg", file_type="IMAGE", source_device="Cam-Skew")
    ev2 = _new_evidence(db_session, case, filename="ntp_log.csv", file_type="LOG", source_device="Server-NTP")

    raw1 = datetime(2026, 6, 1, 11, 0, 0, tzinfo=timezone.utc)
    aligned1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    obs1 = _new_obs(
        db_session, case, ev1,
        timestamp_raw=raw1.isoformat(),
        timestamp_utc=raw1,
        aligned_timestamp_utc=aligned1,
        clock_offset_seconds=-3600.0,
        uncertainty_seconds=2.0,
    )
    obs2 = _new_obs(
        db_session, case, ev2,
        timestamp_raw=t2.isoformat(),
        timestamp_type="SYSTEM_LOG",
        timestamp_utc=t2,
        aligned_timestamp_utc=t2,
        uncertainty_seconds=1.0,
    )
    c1 = _new_claim(db_session, case, ev1, claim_text="Camera shutter", modality="image", obs=obs1, temporal_start_utc=raw1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Door unlock", modality="log", obs=obs2, temporal_start_utc=t2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    assert [a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY"] == []


def test_03_missing_or_ambiguous_timezone_suppresses_temporal_conflict(db_session: Session):
    case = _new_case(db_session, "Ambiguous Timezone")
    ev1 = _new_evidence(db_session, case, filename="local.jpg", file_type="IMAGE", source_device="Cam-Local")
    ev2 = _new_evidence(db_session, case, filename="utc.log", file_type="LOG", source_device="Srv-UTC")

    t_utc = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    obs1 = _new_obs(
        db_session, case, ev1,
        timestamp_raw="2026:06:01 10:00:00",
        timezone_status="UNKNOWN",
        timestamp_utc=None,
        aligned_timestamp_utc=None,
        alignment_status="TIMEZONE_UNKNOWN",
    )
    obs2 = _new_obs(
        db_session, case, ev2,
        timestamp_raw=t_utc.isoformat(),
        timestamp_type="SYSTEM_LOG",
        timezone_status="EXPLICIT",
        timestamp_utc=t_utc,
        aligned_timestamp_utc=t_utc,
        alignment_status="NORMALIZED",
    )
    c1 = _new_claim(db_session, case, ev1, claim_text="Photo captured", modality="image", obs=obs1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Log captured", modality="log", obs=obs2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    temporal = next(a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY")
    assert temporal.decision_state == "SUPPRESSED"
    assert temporal.is_conflict is False
    assert any("timezone" in r for r in temporal.suppression_reasons)


def test_04_insufficient_anchors_suppresses_temporal_conflict(db_session: Session):
    case = _new_case(db_session, "Insufficient Anchors")
    ev1 = _new_evidence(db_session, case, filename="a.jpg", file_type="IMAGE", source_device="Cam-A")
    ev2 = _new_evidence(db_session, case, filename="b.log", file_type="LOG", source_device="Log-B")

    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    obs1 = _new_obs(db_session, case, ev1, timestamp_raw=t1.isoformat(), timestamp_utc=t1, aligned_timestamp_utc=None, alignment_status="INSUFFICIENT_ANCHORS")
    obs2 = _new_obs(db_session, case, ev2, timestamp_raw=t2.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t2, aligned_timestamp_utc=t2, alignment_status="NORMALIZED")

    c1 = _new_claim(db_session, case, ev1, claim_text="Cam A capture", obs=obs1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Log B entry", obs=obs2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    temporal = next(a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY")
    assert temporal.decision_state == "SUPPRESSED"
    assert temporal.is_conflict is False
    assert "insufficient_clock_anchors" in temporal.suppression_reasons


def test_05_overlapping_uncertainty_intervals_suppress_temporal_conflict(db_session: Session):
    case = _new_case(db_session, "Uncertainty Overlap")
    ev1 = _new_evidence(db_session, case, filename="u1.jpg", source_device="Cam-1")
    ev2 = _new_evidence(db_session, case, filename="u2.log", source_device="Log-1")

    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 10, 0, 8, tzinfo=timezone.utc)
    obs1 = _new_obs(db_session, case, ev1, timestamp_raw=t1.isoformat(), timestamp_utc=t1, aligned_timestamp_utc=t1, uncertainty_seconds=5.0)
    obs2 = _new_obs(db_session, case, ev2, timestamp_raw=t2.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t2, aligned_timestamp_utc=t2, uncertainty_seconds=5.0)

    c1 = _new_claim(db_session, case, ev1, claim_text="Event A", obs=obs1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Event B", obs=obs2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    temporal = next(a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY")
    assert temporal.decision_state == "SUPPRESSED"
    assert temporal.is_conflict is False
    assert temporal.suppression_reasons == ["uncertainty_interval_overlap"]
    assert temporal.temporal_delta_seconds == pytest.approx(8.0)
    assert temporal.combined_uncertainty_seconds == pytest.approx(10.0)


def test_06_incompatible_timestamp_types_exif_vs_mtime_suppressed(db_session: Session):
    case = _new_case(db_session, "Incompatible Timestamp Types")
    ev1 = _new_evidence(db_session, case, filename="photo.jpg", file_type="IMAGE", source_device="Cam-1")
    ev2 = _new_evidence(db_session, case, filename="photo_copy.jpg", file_type="IMAGE", source_device="Workstation-1")

    t_cap = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t_mod = datetime(2026, 6, 3, 16, 0, 0, tzinfo=timezone.utc)
    obs1 = _new_obs(db_session, case, ev1, timestamp_raw=t_cap.isoformat(), timestamp_type="EXIF_CAPTURE", timestamp_utc=t_cap, aligned_timestamp_utc=t_cap)
    obs2 = _new_obs(db_session, case, ev2, timestamp_raw=t_mod.isoformat(), timestamp_type="FILE_MODIFIED", source_field="file_mtime", timestamp_utc=t_mod, aligned_timestamp_utc=t_mod)

    c1 = _new_claim(db_session, case, ev1, claim_text="Photo EXIF capture time", obs=obs1)
    c2 = _new_claim(db_session, case, ev2, claim_text="File system mtime copy", obs=obs2)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="CROSS_MODAL_REFERENCE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    temporal = next(a for a in res["assessments"] if a.conflict_category == "TEMPORAL_INCONSISTENCY")
    assert temporal.decision_state == "SUPPRESSED"
    assert temporal.is_conflict is False
    assert temporal.suppression_reasons == ["incompatible_timestamp_types"]


def test_07_causal_sequence_impossible_reversal_detected(db_session: Session):
    case = _new_case(db_session, "Causal Reversal")
    ev1 = _new_evidence(db_session, case, filename="cause.log", source_device="Sys-1")
    ev2 = _new_evidence(db_session, case, filename="effect.log", source_device="Sys-2")

    t_cause = datetime(2026, 6, 1, 10, 10, 0, tzinfo=timezone.utc)
    t_effect = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    obs_cause = _new_obs(db_session, case, ev1, timestamp_raw=t_cause.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t_cause, aligned_timestamp_utc=t_cause, uncertainty_seconds=1.0)
    obs_effect = _new_obs(db_session, case, ev2, timestamp_raw=t_effect.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t_effect, aligned_timestamp_utc=t_effect, uncertainty_seconds=1.0)

    c_cause = _new_claim(db_session, case, ev1, claim_text="Credential issued", obs=obs_cause)
    c_effect = _new_claim(db_session, case, ev2, claim_text="Credential used at door", obs=obs_effect)
    rel = _new_rel(db_session, case, c_cause, c_effect, relationship_type="CAUSAL_SEQUENCE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 1
    row = res["assessments"][0]
    assert row.conflict_category == "TEMPORAL_INCONSISTENCY"
    assert row.severity == "CRITICAL"
    assert row.reasoning_trace["rule"] == "temporal_causal_order_reversal"


# ---------------------------------------------------------------------------
# Tests 8 - 15: Semantic Contradiction & Guardrails
# ---------------------------------------------------------------------------

def test_08_genuine_semantic_contradiction_detected(db_session: Session):
    case = _new_case(db_session, "Semantic Polarity")
    ev1 = _new_evidence(db_session, case, filename="stmt1.txt")
    ev2 = _new_evidence(db_session, case, filename="stmt2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Subject entered Server Room 1", subject="John Doe", predicate="location", object_value="Server Room 1", polarity="affirmative")
    c2 = _new_claim(db_session, case, ev2, claim_text="Subject did not enter Server Room 1", subject="John Doe", predicate="location", object_value="Server Room 1", polarity="negative")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 1
    sem = res["assessments"][0]
    assert sem.conflict_category == "SEMANTIC_CONTRADICTION"
    assert sem.decision_state == "DETECTED"
    assert sem.is_conflict is True
    assert sem.semantic_contradiction_score is None  # No fake NLI probabilities


def test_09_different_wording_without_contradiction_not_flagged(db_session: Session):
    case = _new_case(db_session, "Harmless Paraphrase")
    ev1 = _new_evidence(db_session, case, filename="w1.txt")
    ev2 = _new_evidence(db_session, case, filename="w2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Subject was in Room 101", subject="John Doe", predicate="location", object_value="Room 101", polarity="affirmative")
    c2 = _new_claim(db_session, case, ev2, claim_text="Subject was observed inside Rm 101", subject="John Doe", predicate="located_at", object_value="Rm 101", polarity="affirmative")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    assert not [a for a in res["assessments"] if a.conflict_category == "SEMANTIC_CONTRADICTION"]


def test_10_unverified_manual_claim_never_asserts_contradiction(db_session: Session):
    case = _new_case(db_session, "Unverified Manual Claim")
    ev1 = _new_evidence(db_session, case, filename="sys.log", file_type="LOG")
    ev2 = _new_evidence(db_session, case, filename="note.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Door was locked", subject="Door-A", predicate="lock_state", object_value="locked", polarity="affirmative")
    manual = create_manual_claim(
        db_session,
        case_id=case.id,
        evidence_id=ev2.id,
        claim_text="Door was unlocked per witness",
        modality="document",
        claim_type="entity_attribute",
        investigator_attribution="Det. Smith",
        subject="Door-A",
        predicate="lock_state",
        object_value="unlocked",
        polarity="affirmative",
        event_reference="event_alpha",
    )
    rel = _new_rel(db_session, case, c1, manual, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    sem = next(a for a in res["assessments"] if a.conflict_category == "SEMANTIC_CONTRADICTION")
    assert sem.decision_state == "SUPPRESSED"
    assert sem.is_conflict is False
    assert "unverified_manual_claim" in sem.suppression_reasons

    # Once explicitly verified by an analyst, deterministic contradiction becomes eligible
    verify_claim(
        db_session,
        case_id=case.id,
        claim_id=manual.id,
        verification_status="VERIFIED_BY_ANALYST",
        reviewer_attribution="Lead",
    )
    res2 = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res2["detected_count"] == 1
    assert res2["assessments"][0].decision_state == "DETECTED"


def test_11_opposing_attributes_on_different_entities_never_conflict(db_session: Session):
    case = _new_case(db_session, "Different Entities")
    ev1 = _new_evidence(db_session, case, filename="e1.txt")
    ev2 = _new_evidence(db_session, case, filename="e2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Alice entered Building B", subject="Alice", predicate="location", object_value="Building B", polarity="affirmative")
    c2 = _new_claim(db_session, case, ev2, claim_text="Bob entered Garage C", subject="Bob", predicate="location", object_value="Garage C", polarity="affirmative")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    assert not [a for a in res["assessments"] if a.conflict_category == "SEMANTIC_CONTRADICTION"]


def test_12_same_entity_across_distinct_events_or_times_suppressed(db_session: Session):
    case = _new_case(db_session, "Same Entity Different Events")
    ev1 = _new_evidence(db_session, case, filename="morning.log", file_type="LOG")
    ev2 = _new_evidence(db_session, case, filename="noon.log", file_type="LOG")

    c1 = _new_claim(db_session, case, ev1, claim_text="Door locked at shift start", subject="Door-Main", predicate="door_state", object_value="locked", event_reference="evt_0800")
    c2 = _new_claim(db_session, case, ev2, claim_text="Door unlocked at delivery", subject="Door-Main", predicate="door_state", object_value="unlocked", event_reference="evt_1200")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_ENTITY")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    sem = next(a for a in res["assessments"] if a.conflict_category == "SEMANTIC_CONTRADICTION")
    assert sem.decision_state == "SUPPRESSED"
    assert "distinct_event_context" in sem.suppression_reasons


def test_13_minilm_similarity_alone_never_creates_conflict(db_session: Session):
    case = _new_case(db_session, "MiniLM Retrieval Only")
    ev1 = _new_evidence(db_session, case, filename="doc1.txt")
    ev2 = _new_evidence(db_session, case, filename="doc2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Technician inspected rack three", subject="Tech", predicate="action", object_value="inspected rack three")
    c2 = _new_claim(db_session, case, ev2, claim_text="Technician documented cooling fan", subject="Tech", predicate="action", object_value="documented cooling fan")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT", supporting_signals={"minilm_cosine": 0.94})

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0


def test_14_missing_predicate_or_object_never_guesses_conflict(db_session: Session):
    case = _new_case(db_session, "Missing Structured Slot")
    ev1 = _new_evidence(db_session, case, filename="m1.txt")
    ev2 = _new_evidence(db_session, case, filename="m2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Subject observed", subject="Alice", predicate="location", object_value="Hallway")
    c2 = _new_claim(db_session, case, ev2, claim_text="No specific room recorded", subject="Alice", predicate="location", object_value=None)
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0


def test_15_conditional_hypothetical_or_uncertain_claims_suppressed(db_session: Session):
    case = _new_case(db_session, "Conditional Hypothetical")
    ev1 = _new_evidence(db_session, case, filename="fact.log")
    ev2 = _new_evidence(db_session, case, filename="hypo.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Badge granted entry to Vault", subject="User-X", predicate="access_status", object_value="granted", polarity="affirmative")
    c2 = _new_claim(db_session, case, ev2, claim_text="Subject might have been denied if firewall reset", subject="User-X", predicate="access_status", object_value="denied", polarity="uncertain")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["detected_count"] == 0
    sem = next(a for a in res["assessments"] if a.conflict_category == "SEMANTIC_CONTRADICTION")
    assert sem.decision_state == "SUPPRESSED"
    assert "uncertain_conditional_or_hypothetical_claim" in sem.suppression_reasons


# ---------------------------------------------------------------------------
# Tests 16 - 21: Cross-Modal & Provenance Checks
# ---------------------------------------------------------------------------

def test_16_verified_cross_modal_incompatibility_detected(db_session: Session):
    case = _new_case(db_session, "Cross Modal Conflict")
    ev_img = _new_evidence(db_session, case, filename="panel.png", file_type="IMAGE", source_device="Cam-Lobby")
    ev_log = _new_evidence(db_session, case, filename="badge.log", file_type="LOG", source_device="Badge-Ctrl")

    c_ocr = _new_claim(
        db_session, case, ev_img,
        claim_text="Panel OCR reads ACCESS DENIED",
        modality="image",
        claim_type="document_attribute",
        subject="Badge-77",
        predicate="access_status",
        object_value="denied",
        extraction_method="tesseract_ocr",
        extraction_confidence=0.91,
    )
    c_log = _new_claim(
        db_session, case, ev_log,
        claim_text="Controller log records ACCESS GRANTED",
        modality="log",
        claim_type="log_event",
        subject="Badge-77",
        predicate="access_status",
        object_value="granted",
        extraction_confidence=0.99,
    )
    rel = _new_rel(db_session, case, c_ocr, c_log, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    cm = next(a for a in res["assessments"] if a.conflict_category == "CROSS_MODAL_INCONSISTENCY")
    assert cm.decision_state == "DETECTED"
    assert cm.is_conflict is True
    assert cm.severity == "HIGH"


def test_17_low_confidence_ocr_suppressed_and_borderline_requires_review(db_session: Session):
    case = _new_case(db_session, "OCR Confidence Gates")
    ev_img = _new_evidence(db_session, case, filename="blurry.png", file_type="IMAGE", source_device="Cam-Blur")
    ev_log = _new_evidence(db_session, case, filename="ctrl.log", file_type="LOG", source_device="Badge-Ctrl")

    c_low = _new_claim(
        db_session, case, ev_img,
        claim_text="OCR blurry read denied",
        modality="image",
        claim_type="document_attribute",
        subject="Badge-88",
        predicate="access_status",
        object_value="denied",
        extraction_method="tesseract_ocr",
        extraction_confidence=0.42,
    )
    c_log = _new_claim(
        db_session, case, ev_log,
        claim_text="Badge log granted",
        modality="log",
        subject="Badge-88",
        predicate="access_status",
        object_value="granted",
    )
    rel_low = _new_rel(db_session, case, c_low, c_log, relationship_type="SAME_EVENT")

    res_low = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel_low.id])
    cm_low = next(a for a in res_low["assessments"] if a.conflict_category == "CROSS_MODAL_INCONSISTENCY")
    assert cm_low.decision_state == "SUPPRESSED"
    assert cm_low.is_conflict is False
    assert "low_confidence_ocr_or_asr" in cm_low.suppression_reasons

    # Marginal confidence (0.65 >= 0.60 and < 0.75) triggers REQUIRES_REVIEW
    c_mid = _new_claim(
        db_session, case, ev_img,
        claim_text="OCR medium read denied",
        modality="image",
        claim_type="document_attribute",
        subject="Badge-89",
        predicate="access_status",
        object_value="denied",
        extraction_method="tesseract_ocr",
        extraction_confidence=0.65,
    )
    c_log2 = _new_claim(
        db_session, case, ev_log,
        claim_text="Badge log granted",
        modality="log",
        subject="Badge-89",
        predicate="access_status",
        object_value="granted",
    )
    rel_mid = _new_rel(db_session, case, c_mid, c_log2, relationship_type="SAME_EVENT")
    res_mid = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel_mid.id])
    cm_mid = next(a for a in res_mid["assessments"] if a.conflict_category == "CROSS_MODAL_INCONSISTENCY")
    assert cm_mid.decision_state == "REQUIRES_REVIEW"
    assert cm_mid.human_review_required is True


def test_18_clip_similarity_alone_never_flags_cross_modal_conflict(db_session: Session):
    case = _new_case(db_session, "CLIP Similarity Guard")
    ev1 = _new_evidence(db_session, case, filename="frame.jpg", file_type="IMAGE")
    ev2 = _new_evidence(db_session, case, filename="report.txt", file_type="DOCUMENT")

    c1 = _new_claim(
        db_session, case, ev1,
        claim_text="CLIP embedding retrieval signal",
        modality="image",
        claim_type="entity_attribute",
        subject="Object-1",
        predicate="location",
        object_value="Dock",
        extraction_method="clip_vit_b32",
    )
    c2 = _new_claim(db_session, case, ev2, claim_text="Object at Roof", modality="document", subject="Object-1", predicate="location", object_value="Roof")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="CROSS_MODAL_REFERENCE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    cm = next(a for a in res["assessments"] if a.conflict_category == "CROSS_MODAL_INCONSISTENCY")
    assert cm.decision_state == "SUPPRESSED"
    assert "clip_similarity_without_deterministic_identity" in cm.suppression_reasons


def test_19_genuine_provenance_inconsistency_and_ingest_caveat(db_session: Session):
    case = _new_case(db_session, "Provenance Mismatch")
    ev1 = _new_evidence(db_session, case, filename="img1.jpg", file_type="IMAGE", source_device="Canon-EOS-R5-SN111")
    ev2 = _new_evidence(db_session, case, filename="img2.jpg", file_type="IMAGE", source_device="Nikon-Z6-SN999")

    c1 = _new_claim(db_session, case, ev1, claim_text="Device record 1", modality="image", subject="Item", predicate="device_id", object_value="Canon-EOS-R5-SN111")
    c2 = _new_claim(db_session, case, ev2, claim_text="Device record 2", modality="image", subject="Item", predicate="device_id", object_value="Nikon-Z6-SN999")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_DEVICE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    prov = next(a for a in res["assessments"] if a.conflict_category == "PROVENANCE_INCONSISTENCY")
    assert prov.decision_state == "DETECTED"
    assert prov.is_conflict is True
    assert prov.severity == "HIGH"
    assert "ingestion onward" in prov.uncertainty_and_limitations


def test_20_benign_media_transformations_suppressed(db_session: Session):
    case = _new_case(db_session, "Benign Transform")
    ev1 = _new_evidence(
        db_session, case, filename="raw.jpg", file_type="IMAGE",
        source_device="Cam-1",
        transformations=[{"operation": "exif_orientation", "detail": "Rotated per EXIF tag 6"}],
    )
    ev2 = _new_evidence(
        db_session, case, filename="decoded.png", file_type="IMAGE",
        source_device="Cam-1",
        transformations=[{"operation": "decode_to_rgb", "detail": "PIL RGB decode for CLIP"}],
    )
    c1 = _new_claim(db_session, case, ev1, claim_text="EXIF orientation normalized", modality="image", source_field="exif_orientation")
    c2 = _new_claim(db_session, case, ev2, claim_text="RGB decode completed", modality="image", source_field="decode_to_rgb")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_DEVICE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    prov = next(a for a in res["assessments"] if a.conflict_category == "PROVENANCE_INCONSISTENCY")
    assert prov.decision_state == "SUPPRESSED"
    assert prov.is_conflict is False
    assert "benign_ingestion_or_decoding_transformation" in prov.suppression_reasons


def test_21_missing_provenance_metadata_never_asserts_tampering(db_session: Session):
    case = _new_case(db_session, "Missing Provenance")
    ev1 = _new_evidence(db_session, case, filename="a.bin", source_device=None, create_provenance=False)
    ev2 = _new_evidence(db_session, case, filename="b.bin", source_device=None, create_provenance=False)

    c1 = _new_claim(db_session, case, ev1, claim_text="Asset A header")
    c2 = _new_claim(db_session, case, ev2, claim_text="Asset B header")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_DEVICE")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    prov = next(a for a in res["assessments"] if a.conflict_category == "PROVENANCE_INCONSISTENCY")
    assert prov.decision_state == "SUPPRESSED"
    assert prov.is_conflict is False
    assert "missing_provenance_metadata" in prov.suppression_reasons


# ---------------------------------------------------------------------------
# Tests 22 - 30: Corroboration, Eligibility, Non-Mutation, Versioning, Analysts
# ---------------------------------------------------------------------------

def test_22_single_source_insufficient_corroboration_never_conflict(db_session: Session):
    case = _new_case(db_session, "Single Source Only")
    ev1 = _new_evidence(db_session, case, filename="solo.txt")
    _new_claim(db_session, case, ev1, claim_text="Uncorroborated statement")

    res = analyze_case_conflicts(db_session, case.id)
    assert res["detected_count"] == 0
    assert res["insufficient_information_count"] == 1
    row = res["assessments"][0]
    assert row.conflict_category == "INSUFFICIENT_CORROBORATION"
    assert row.decision_state == "INSUFFICIENT_INFORMATION"
    assert row.is_conflict is False
    assert row.severity == "INFO"
    assert "single_source_only" in row.suppression_reasons


def test_23_ineligible_and_rejected_relationships_excluded(db_session: Session):
    case = _new_case(db_session, "Ineligible Relationships")
    ev1 = _new_evidence(db_session, case, filename="r1.txt")
    ev2 = _new_evidence(db_session, case, filename="r2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Room A", subject="X", predicate="location", object_value="Room A", polarity="affirmative")
    c2 = _new_claim(db_session, case, ev2, claim_text="Not Room A", subject="X", predicate="location", object_value="Room A", polarity="negative")
    rel_unverified = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT", link_status="POSSIBLY_RELATED", review_status="UNREVIEWED")

    c3 = _new_claim(db_session, case, ev1, claim_text="Room B", subject="Y", predicate="location", object_value="Room B", polarity="affirmative")
    c4 = _new_claim(db_session, case, ev2, claim_text="Not Room B", subject="Y", predicate="location", object_value="Room B", polarity="negative")
    rel_rejected = _new_rel(db_session, case, c3, c4, relationship_type="SAME_EVENT", link_status="RELATED", review_status="REJECTED")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel_unverified.id, rel_rejected.id])
    assert res["evaluated_relationships_count"] == 0
    assert res["skipped_ineligible_relationships_count"] == 2
    assert res["detected_count"] == 0


def test_24_superseded_claims_excluded_from_conflict_detection(db_session: Session):
    case = _new_case(db_session, "Superseded Claims")
    ev1 = _new_evidence(db_session, case, filename="s1.txt")
    ev2 = _new_evidence(db_session, case, filename="s2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Old v1 locked", subject="Door", predicate="state", object_value="locked", is_superseded=True)
    c2 = _new_claim(db_session, case, ev2, claim_text="Current unlocked", subject="Door", predicate="state", object_value="unlocked")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert res["evaluated_relationships_count"] == 0
    assert res["skipped_ineligible_relationships_count"] == 1
    assert res["detected_count"] == 0


def test_25_conflicting_claims_and_relationships_preserved_verbatim(db_session: Session):
    case = _new_case(db_session, "Non Destructive Preservation")
    ev1 = _new_evidence(db_session, case, filename="p1.txt")
    ev2 = _new_evidence(db_session, case, filename="p2.txt")

    c1 = _new_claim(db_session, case, ev1, claim_text="Vault open", subject="Vault", predicate="state", object_value="open", verification_status="VERIFIED_BY_ANALYST")
    c2 = _new_claim(db_session, case, ev2, claim_text="Vault closed", subject="Vault", predicate="state", object_value="closed", verification_status="VERIFIED_BY_ANALYST")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    db_session.refresh(c1)
    db_session.refresh(c2)
    db_session.refresh(rel)
    assert c1.verification_status == "VERIFIED_BY_ANALYST"
    assert c2.verification_status == "VERIFIED_BY_ANALYST"
    assert c1.is_superseded is False
    assert c2.is_superseded is False
    assert rel.link_status == "RELATED"
    assert rel.review_status == "CONFIRMED"


def test_26_cross_case_isolation_and_sql_triggers(db_session: Session):
    case_a = _new_case(db_session, "Isolation A")
    case_b = _new_case(db_session, "Isolation B")
    ev_a1 = _new_evidence(db_session, case_a, filename="a1.txt")
    ev_a2 = _new_evidence(db_session, case_a, filename="a2.txt")
    c_a1 = _new_claim(db_session, case_a, ev_a1, claim_text="Yes", subject="S", predicate="state", object_value="open")
    c_a2 = _new_claim(db_session, case_a, ev_a2, claim_text="No", subject="S", predicate="state", object_value="closed")
    rel_a = _new_rel(db_session, case_a, c_a1, c_a2, relationship_type="SAME_EVENT")

    # Cross-case ORM insertion rejected
    bad_orm = ConflictAssessment(
        case_id=case_b.id,
        relationship_id=rel_a.id,
        conflict_category="SEMANTIC_CONTRADICTION",
        decision_state="DETECTED",
        is_conflict=True,
        severity="HIGH",
        detection_method=DETECTION_METHOD,
        model_or_rule_version="v1",
        uncertainty_and_limitations="Cross-case test",
    )
    db_session.add(bad_orm)
    with pytest.raises(ValueError):
        db_session.flush()
    db_session.rollback()

    # Cross-case raw SQL INSERT blocked by DB trigger/FK
    now_iso = datetime.now(timezone.utc).isoformat()
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO conflict_assessments (
                    case_id, relationship_id, conflict_category, is_conflict, severity,
                    involved_evidence_ids, involved_claim_ids, detection_method, model_or_rule_version,
                    supporting_observations, contradicting_observations, uncertainty_and_limitations,
                    reasoning_trace, assessment_status, review_history, created_at, updated_at
                ) VALUES (
                    :cid, :rid, 'SEMANTIC_CONTRADICTION', 1, 'HIGH',
                    '[]', '[]', 'raw_sql', 'v1',
                    '[]', '[]', 'raw', '{}', 'OPEN', '[]', :ts, :ts
                )
                """
            ),
            {"cid": case_b.id, "rid": rel_a.id, "ts": now_iso},
        )
    db_session.rollback()

    # Analyze rejects cross-case relationship_id lookup
    with pytest.raises(LookupError):
        analyze_case_conflicts(db_session, case_b.id, relationship_ids=[rel_a.id])


def test_27_idempotent_reanalysis_no_duplicates(db_session: Session):
    case = _new_case(db_session, "Idempotent Reanalysis")
    ev1 = _new_evidence(db_session, case, filename="i1.txt")
    ev2 = _new_evidence(db_session, case, filename="i2.txt")
    c1 = _new_claim(db_session, case, ev1, claim_text="Open", subject="Gate", predicate="state", object_value="open")
    c2 = _new_claim(db_session, case, ev2, claim_text="Closed", subject="Gate", predicate="state", object_value="closed")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    r1 = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert r1["detected_count"] == 1
    first_id = r1["assessments"][0].id

    r2 = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    assert r2["preserved_existing_decisions"] == 1
    assert r2["assessments"][0].id == first_id
    total_rows = db_session.query(ConflictAssessment).filter(ConflictAssessment.case_id == case.id).count()
    assert total_rows == 1


def test_28_detector_version_upgrade_preserves_history(db_session: Session):
    case = _new_case(db_session, "Version Upgrade")
    ev1 = _new_evidence(db_session, case, filename="v1.txt")
    ev2 = _new_evidence(db_session, case, filename="v2.txt")
    c1 = _new_claim(db_session, case, ev1, claim_text="Room 1", subject="Person", predicate="location", object_value="Room 1")
    c2 = _new_claim(db_session, case, ev2, claim_text="Room 2", subject="Person", predicate="location", object_value="Room 2")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    r1 = analyze_case_conflicts(
        db_session, case.id, relationship_ids=[rel.id],
        config=ConflictDetectionConfig(detector_version="conflict_detector_v1.0.0"),
    )
    old_id = r1["assessments"][0].id

    r2 = analyze_case_conflicts(
        db_session, case.id, relationship_ids=[rel.id],
        config=ConflictDetectionConfig(detector_version="conflict_detector_v2.0.0"),
    )
    assert r2["superseded_historical_assessments"] == 1
    new_row = r2["assessments"][0]
    assert new_row.id != old_id
    assert new_row.is_current is True
    assert new_row.model_or_rule_version == "conflict_detector_v2.0.0"

    old_row = db_session.query(ConflictAssessment).filter(ConflictAssessment.id == old_id).first()
    assert old_row.is_current is False
    assert old_row.superseded_by_assessment_id == new_row.id


def test_29_analyst_review_decisions_never_overwritten(db_session: Session):
    case = _new_case(db_session, "Analyst Review Preserved")
    ev1 = _new_evidence(db_session, case, filename="an1.txt")
    ev2 = _new_evidence(db_session, case, filename="an2.txt")
    c1 = _new_claim(db_session, case, ev1, claim_text="Granted", subject="User", predicate="access_status", object_value="granted")
    c2 = _new_claim(db_session, case, ev2, claim_text="Denied", subject="User", predicate="access_status", object_value="denied")
    rel = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    r1 = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel.id])
    row = r1["assessments"][0]
    row.assessment_status = "ACCEPTED"
    row.reviewer_decision = "CONFIRMED_FALSE_LOG_ARTIFACT"
    row.reviewer_notes = "Analyst verified badge controller reboot explanation."
    row.review_history = [{"reviewer": "LeadAnalyst", "decision": "ACCEPTED"}]
    db_session.commit()

    # Re-run under BOTH same version and upgraded version
    r2 = analyze_case_conflicts(
        db_session, case.id, relationship_ids=[rel.id],
        config=ConflictDetectionConfig(detector_version="conflict_detector_v2.0.0"),
    )
    assert r2["preserved_analyst_decisions"] == 1
    db_session.refresh(row)
    assert row.assessment_status == "ACCEPTED"
    assert row.reviewer_decision == "CONFIRMED_FALSE_LOG_ARTIFACT"
    assert row.reviewer_notes == "Analyst verified badge controller reboot explanation."
    assert row.review_history == [{"reviewer": "LeadAnalyst", "decision": "ACCEPTED"}]


def test_30_decision_state_and_severity_decoupled(db_session: Session):
    case = _new_case(db_session, "Decoupled State and Severity")
    ev1 = _new_evidence(db_session, case, filename="d1.log", source_device="Sys-1")
    ev2 = _new_evidence(db_session, case, filename="d2.log", source_device="Sys-2")

    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 10, 0, 5, tzinfo=timezone.utc)
    obs1 = _new_obs(db_session, case, ev1, timestamp_raw=t1.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t1, aligned_timestamp_utc=t1, uncertainty_seconds=1.0)
    obs2 = _new_obs(db_session, case, ev2, timestamp_raw=t2.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t2, aligned_timestamp_utc=t2, uncertainty_seconds=1.0)
    c1 = _new_claim(db_session, case, ev1, claim_text="Log 1", modality="log", obs=obs1)
    c2 = _new_claim(db_session, case, ev2, claim_text="Log 2", modality="log", obs=obs2)
    rel_marginal = _new_rel(db_session, case, c1, c2, relationship_type="SAME_EVENT")

    res = analyze_case_conflicts(db_session, case.id, relationship_ids=[rel_marginal.id])
    row = res["assessments"][0]
    assert row.decision_state == "REQUIRES_REVIEW"
    assert row.severity == "LOW"
    assert row.is_conflict is True


# ---------------------------------------------------------------------------
# Tests 31 & 32: REST API Endpoints & Non-Destructive Legacy SQLite Migration
# ---------------------------------------------------------------------------

def test_31_api_endpoints_filtering_pagination_and_openapi(db_session: Session):
    paths = app.openapi()["paths"]
    for route in (
        "/api/cases/{case_id}/conflicts/analyze",
        "/api/cases/{case_id}/conflicts",
        "/api/cases/{case_id}/conflicts/{conflict_id}",
        "/api/v1/cases/{case_id}/conflicts/analyze",
        "/api/v1/cases/{case_id}/conflicts",
        "/api/v1/cases/{case_id}/conflicts/{conflict_id}",
    ):
        assert route in paths, f"Missing OpenAPI route: {route}"

    case_a = _new_case(db_session, "API Case A")
    case_b = _new_case(db_session, "API Case B")
    ev1 = _new_evidence(db_session, case_a, filename="api1.txt")
    ev2 = _new_evidence(db_session, case_a, filename="api2.txt")

    c1 = _new_claim(db_session, case_a, ev1, claim_text="Yes", subject="Door", predicate="state", object_value="open")
    c2 = _new_claim(db_session, case_a, ev2, claim_text="No", subject="Door", predicate="state", object_value="closed")
    rel1 = _new_rel(db_session, case_a, c1, c2, relationship_type="SAME_EVENT")

    c3 = _new_claim(db_session, case_a, ev1, claim_text="Hypothetical open", subject="Safe", predicate="state", object_value="open", polarity="affirmative")
    c4 = _new_claim(db_session, case_a, ev2, claim_text="Safe might be closed", subject="Safe", predicate="state", object_value="closed", polarity="uncertain")
    rel2 = _new_rel(db_session, case_a, c3, c4, relationship_type="SAME_EVENT")

    post_res = analyze_case_conflicts_endpoint(case_id=case_a.id, payload=ConflictAnalyzeRequest(), db=db_session)
    assert post_res.detected_count == 1
    assert post_res.suppressed_count == 1
    assert "not determine which claim is true" in post_res.disclaimer

    # include_suppressed=False excludes SUPPRESSED row
    only_active = list_case_conflicts_endpoint(case_id=case_a.id, include_suppressed=False, db=db_session)
    assert only_active.total == 1
    assert only_active.items[0].decision_state == "DETECTED"

    # Full list deterministic ordering: DETECTED before SUPPRESSED
    all_rows = list_case_conflicts_endpoint(case_id=case_a.id, include_suppressed=True, db=db_session)
    assert all_rows.total == 2
    assert [i.decision_state for i in all_rows.items] == ["DETECTED", "SUPPRESSED"]

    # Detail retrieval & cross-case 404 isolation
    detail = get_case_conflict_detail_endpoint(case_id=case_a.id, conflict_id=all_rows.items[0].id, db=db_session)
    assert detail.assessment.id == all_rows.items[0].id
    assert detail.relationship is not None and detail.relationship.id == rel1.id

    with pytest.raises(HTTPException) as exc_404:
        get_case_conflict_detail_endpoint(case_id=case_b.id, conflict_id=all_rows.items[0].id, db=db_session)
    assert exc_404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_422:
        list_case_conflicts_endpoint(case_id=case_a.id, skip=-1, limit=50, db=db_session)
    assert exc_422.value.status_code == 422


def test_32_legacy_conflict_assessments_sqlite_migration_preserves_history(tmp_path):
    legacy_db = tmp_path / "legacy_pre_2e23.db"
    raw = sqlite3.connect(legacy_db)
    raw.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, case_number TEXT, case_name TEXT);
        CREATE TABLE evidence (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL);
        CREATE TABLE evidence_claims (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, evidence_id INTEGER NOT NULL);
        CREATE TABLE evidence_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL,
            UNIQUE(id, case_id)
        );
        CREATE TABLE conflict_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
            relationship_id INTEGER REFERENCES evidence_relationships(id) ON DELETE SET NULL,
            conflict_category VARCHAR(64) NOT NULL,
            is_conflict BOOLEAN NOT NULL,
            severity VARCHAR(16) NOT NULL,
            involved_evidence_ids JSON NOT NULL,
            involved_claim_ids JSON NOT NULL,
            detection_method VARCHAR(128) NOT NULL,
            model_or_rule_version VARCHAR(100) NOT NULL,
            supporting_observations JSON NOT NULL,
            contradicting_observations JSON NOT NULL,
            temporal_delta_seconds FLOAT,
            combined_uncertainty_seconds FLOAT,
            semantic_contradiction_score FLOAT,
            retrieval_similarity_score FLOAT,
            uncertainty_and_limitations TEXT NOT NULL,
            reasoning_trace JSON NOT NULL,
            assessment_status VARCHAR(48) NOT NULL,
            reviewer_decision VARCHAR(48),
            reviewer_notes TEXT,
            review_history JSON NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            CONSTRAINT ck_conflict_sev_enum CHECK (severity IN ('HIGH', 'MEDIUM', 'LOW', 'INFO')),
            CONSTRAINT ck_conflict_insufficient_not_counted CHECK (
                (conflict_category = 'INSUFFICIENT_CORROBORATION' AND is_conflict = 0) OR
                (conflict_category != 'INSUFFICIENT_CORROBORATION' AND is_conflict = 1)
            )
        );
        INSERT INTO cases(id, case_number, case_name) VALUES (1, 'CAS-LEG-1', 'Legacy Case');
        INSERT INTO evidence_relationships(id, case_id) VALUES (5, 1);
        INSERT INTO conflict_assessments (
            id, case_id, relationship_id, conflict_category, is_conflict, severity,
            involved_evidence_ids, involved_claim_ids, detection_method, model_or_rule_version,
            supporting_observations, contradicting_observations, uncertainty_and_limitations,
            reasoning_trace, assessment_status, reviewer_decision, reviewer_notes, review_history,
            created_at, updated_at
        ) VALUES (
            7, 1, NULL, 'INSUFFICIENT_CORROBORATION', 0, 'INFO',
            '[1]', '[1]', 'legacy_method', 'v0',
            '[]', '[]', 'Legacy note', '{"legacy": true}',
            'SUPPRESSED_INSUFFICIENT_CONTEXT', 'NOTE_ONLY', 'Keep verbatim',
            '[{"reviewer":"alice","at":"2026-01-01"}]',
            '2026-01-01 00:00:00', '2026-01-01 00:00:00'
        );
        """
    )
    raw.commit()
    raw.close()

    eng = create_engine(f"sqlite:///{legacy_db}")
    try:
        migrate_legacy_conflict_assessments_sqlite(eng)
        with eng.begin() as conn:
            install_sqlite_conflict_guards(conn)
            row = conn.execute(
                text(
                    "SELECT id, case_id, conflict_category, is_conflict, decision_state, "
                    "reviewer_notes, review_history, is_current FROM conflict_assessments WHERE id = 7"
                )
            ).mappings().first()
            assert row is not None
            assert row["case_id"] == 1
            assert row["conflict_category"] == "INSUFFICIENT_CORROBORATION"
            assert row["is_conflict"] == 0
            assert row["decision_state"] == "INSUFFICIENT_INFORMATION"
            assert row["reviewer_notes"] == "Keep verbatim"
            assert "alice" in row["review_history"]
            assert row["is_current"] == 1

            # New CRITICAL + SUPPRESSED rows work after migration
            conn.execute(
                text(
                    """
                    INSERT INTO conflict_assessments (
                        case_id, relationship_id, conflict_category, is_conflict, severity,
                        involved_evidence_ids, involved_claim_ids, detection_method, model_or_rule_version,
                        supporting_observations, contradicting_observations, decision_state,
                        uncertainty_and_limitations, reasoning_trace, assessment_status, review_history,
                        created_at, updated_at
                    ) VALUES (
                        1, 5, 'TEMPORAL_INCONSISTENCY', 1, 'CRITICAL',
                        '[1]', '[1]', 'det', 'v1', '[]', '[]', 'DETECTED',
                        'test', '{}', 'OPEN', '[]',
                        '2026-06-01 00:00:00', '2026-06-01 00:00:00'
                    )
                    """
                )
            )
            assert conn.execute(text("PRAGMA integrity_check")).scalar() == "ok"
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# Test 33: Phase 8 Controlled Synthetic Multi-Case Benchmark
# ---------------------------------------------------------------------------

def test_33_phase8_synthetic_benchmark(db_session: Session):
    """Evaluate precision, recall, F1, FP/FN rates, suppression accuracy, latency, CPU & RAM."""
    cases_and_expected: list[tuple[int, int, str, str, bool]] = []
    # Tuple format: (case_id, rel_id, expected_category, expected_decision_state, expect_conflict)

    base_t = datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Temporal positive cases (4) & Temporal suppression negatives (4)
    for i in range(4):
        c = _new_case(db_session, f"Bench-Temp-Pos-{i}")
        e1 = _new_evidence(db_session, c, filename=f"tp1_{i}.jpg", file_type="IMAGE", source_device=f"Cam-{i}")
        e2 = _new_evidence(db_session, c, filename=f"tp2_{i}.log", file_type="LOG", source_device=f"Log-{i}")
        t2 = base_t + timedelta(minutes=15 * (i + 1))
        o1 = _new_obs(db_session, c, e1, timestamp_raw=base_t.isoformat(), timestamp_utc=base_t, aligned_timestamp_utc=base_t, uncertainty_seconds=2.0)
        o2 = _new_obs(db_session, c, e2, timestamp_raw=t2.isoformat(), timestamp_type="SYSTEM_LOG", timestamp_utc=t2, aligned_timestamp_utc=t2, uncertainty_seconds=2.0)
        cl1 = _new_claim(db_session, c, e1, claim_text="Capture", obs=o1)
        cl2 = _new_claim(db_session, c, e2, claim_text="Log", obs=o2)
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "TEMPORAL_INCONSISTENCY", "DETECTED", True))

    for i in range(4):
        c = _new_case(db_session, f"Bench-Temp-Neg-{i}")
        e1 = _new_evidence(db_session, c, filename=f"tn1_{i}.jpg", file_type="IMAGE", source_device=f"CamN-{i}")
        e2 = _new_evidence(db_session, c, filename=f"tn2_{i}.log", file_type="LOG", source_device=f"LogN-{i}")
        o1 = _new_obs(
            db_session, c, e1,
            timestamp_raw=base_t.isoformat(),
            timestamp_utc=base_t if i != 0 else None,
            aligned_timestamp_utc=base_t if i in (2, 3) else None,
            timezone_status="UNKNOWN" if i == 0 else "EXPLICIT",
            alignment_status="INSUFFICIENT_ANCHORS" if i == 1 else "ALIGNED",
            timestamp_type="EXIF_CAPTURE",
            uncertainty_seconds=6.0 if i == 2 else 1.0,
        )
        t2 = base_t + timedelta(seconds=8 if i == 2 else 7200)
        o2 = _new_obs(
            db_session, c, e2,
            timestamp_raw=t2.isoformat(),
            timestamp_type="FILE_MODIFIED" if i == 3 else "SYSTEM_LOG",
            timestamp_utc=t2,
            aligned_timestamp_utc=t2,
            uncertainty_seconds=6.0 if i == 2 else 1.0,
        )
        cl1 = _new_claim(db_session, c, e1, claim_text="Neg A", obs=o1)
        cl2 = _new_claim(db_session, c, e2, claim_text="Neg B", obs=o2)
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "TEMPORAL_INCONSISTENCY", "SUPPRESSED", False))

    # 2. Semantic positive cases (4) & Semantic suppression negatives (4)
    for i in range(4):
        c = _new_case(db_session, f"Bench-Sem-Pos-{i}")
        e1 = _new_evidence(db_session, c, filename=f"sp1_{i}.txt")
        e2 = _new_evidence(db_session, c, filename=f"sp2_{i}.txt")
        cl1 = _new_claim(db_session, c, e1, claim_text="Door open", subject=f"Door-{i}", predicate="state", object_value="open")
        cl2 = _new_claim(db_session, c, e2, claim_text="Door closed", subject=f"Door-{i}", predicate="state", object_value="closed")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "SEMANTIC_CONTRADICTION", "DETECTED", True))

    for i in range(4):
        c = _new_case(db_session, f"Bench-Sem-Neg-{i}")
        e1 = _new_evidence(db_session, c, filename=f"sn1_{i}.txt")
        e2 = _new_evidence(db_session, c, filename=f"sn2_{i}.txt")
        cl1 = _new_claim(
            db_session, c, e1,
            claim_text="Door open",
            subject=f"DoorN-{i}",
            predicate="state",
            object_value="open",
        )
        cl2 = _new_claim(
            db_session, c, e2,
            claim_text="Door might be closed if alert active",
            subject=f"DoorN-{i}",
            predicate="state",
            object_value="closed",
            polarity="uncertain",
            claim_origin="investigator_entered" if i % 2 == 1 else "machine_extracted",
        )
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "SEMANTIC_CONTRADICTION", "SUPPRESSED", False))

    # 3. Cross-modal positives (3), borderline REQUIRES_REVIEW (2), low-confidence suppressed (3)
    for i in range(3):
        c = _new_case(db_session, f"Bench-CM-Pos-{i}")
        e1 = _new_evidence(db_session, c, filename=f"cm1_{i}.png", file_type="IMAGE")
        e2 = _new_evidence(db_session, c, filename=f"cm2_{i}.log", file_type="LOG")
        cl1 = _new_claim(db_session, c, e1, claim_text="OCR denied", modality="image", claim_type="document_attribute", subject=f"B-{i}", predicate="access_status", object_value="denied", extraction_method="tesseract_ocr", extraction_confidence=0.90)
        cl2 = _new_claim(db_session, c, e2, claim_text="Log granted", modality="log", subject=f"B-{i}", predicate="access_status", object_value="granted")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "CROSS_MODAL_INCONSISTENCY", "DETECTED", True))

    for i in range(2):
        c = _new_case(db_session, f"Bench-CM-Rev-{i}")
        e1 = _new_evidence(db_session, c, filename=f"cmr1_{i}.png", file_type="IMAGE")
        e2 = _new_evidence(db_session, c, filename=f"cmr2_{i}.log", file_type="LOG")
        cl1 = _new_claim(db_session, c, e1, claim_text="OCR border denied", modality="image", claim_type="document_attribute", subject=f"BR-{i}", predicate="access_status", object_value="denied", extraction_method="tesseract_ocr", extraction_confidence=0.66)
        cl2 = _new_claim(db_session, c, e2, claim_text="Log granted", modality="log", subject=f"BR-{i}", predicate="access_status", object_value="granted")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "CROSS_MODAL_INCONSISTENCY", "REQUIRES_REVIEW", True))

    for i in range(3):
        c = _new_case(db_session, f"Bench-CM-Neg-{i}")
        e1 = _new_evidence(db_session, c, filename=f"cmn1_{i}.png", file_type="IMAGE")
        e2 = _new_evidence(db_session, c, filename=f"cmn2_{i}.log", file_type="LOG")
        cl1 = _new_claim(db_session, c, e1, claim_text="OCR low denied", modality="image", claim_type="document_attribute", subject=f"BN-{i}", predicate="access_status", object_value="denied", extraction_method="tesseract_ocr", extraction_confidence=0.45)
        cl2 = _new_claim(db_session, c, e2, claim_text="Log granted", modality="log", subject=f"BN-{i}", predicate="access_status", object_value="granted")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "CROSS_MODAL_INCONSISTENCY", "SUPPRESSED", False))

    # 4. Provenance positive (2) & benign transform suppressed (2)
    for i in range(2):
        c = _new_case(db_session, f"Bench-Prov-Pos-{i}")
        e1 = _new_evidence(db_session, c, filename=f"pp1_{i}.jpg", source_device="Sony-A7-1")
        e2 = _new_evidence(db_session, c, filename=f"pp2_{i}.jpg", source_device="Canon-R6-2")
        cl1 = _new_claim(db_session, c, e1, claim_text="Dev1")
        cl2 = _new_claim(db_session, c, e2, claim_text="Dev2")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_DEVICE")
        cases_and_expected.append((c.id, rel.id, "PROVENANCE_INCONSISTENCY", "DETECTED", True))

    for i in range(2):
        c = _new_case(db_session, f"Bench-Prov-Neg-{i}")
        e1 = _new_evidence(db_session, c, filename=f"pn1_{i}.jpg", source_device="Sony-A7-1", transformations=[{"operation": "exif_orientation"}])
        e2 = _new_evidence(db_session, c, filename=f"pn2_{i}.png", source_device="Sony-A7-1", transformations=[{"operation": "decode_to_rgb"}])
        cl1 = _new_claim(db_session, c, e1, claim_text="Orientation")
        cl2 = _new_claim(db_session, c, e2, claim_text="RGB decode")
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_DEVICE")
        cases_and_expected.append((c.id, rel.id, "PROVENANCE_INCONSISTENCY", "SUPPRESSED", False))

    # 5. Insufficient corroboration cases (2)
    for i in range(2):
        c = _new_case(db_session, f"Bench-Insuff-{i}")
        e1 = _new_evidence(db_session, c, filename=f"in1_{i}.txt")
        e2 = _new_evidence(db_session, c, filename=f"in2_{i}.txt")
        cl1 = _new_claim(db_session, c, e1, claim_text="Text without predicate 1", subject=None, predicate=None, object_value=None)
        cl2 = _new_claim(db_session, c, e2, claim_text="Text without predicate 2", subject=None, predicate=None, object_value=None)
        rel = _new_rel(db_session, c, cl1, cl2, relationship_type="SAME_EVENT")
        cases_and_expected.append((c.id, rel.id, "INSUFFICIENT_CORROBORATION", "INSUFFICIENT_INFORMATION", False))

    tracemalloc.start()
    wall_t0 = time.perf_counter()
    cpu_t0 = time.process_time()

    per_cat: dict[str, dict[str, int]] = {}
    suppression_correct = 0
    suppression_total = 0
    review_count = 0
    insufficient_count = 0

    for cid, rid, exp_cat, exp_state, exp_conflict in cases_and_expected:
        res = analyze_case_conflicts(db_session, cid, relationship_ids=[rid])
        bucket = per_cat.setdefault(exp_cat, {"tp": 0, "fp": 0, "fn": 0, "tn": 0})
        match = next((a for a in res["assessments"] if a.conflict_category == exp_cat), None)
        assert match is not None, f"Missing expected finding {exp_cat} for case {cid}"
        assert match.decision_state == exp_state, f"Case {cid} {exp_cat}: expected {exp_state}, got {match.decision_state}"

        if match.decision_state == "REQUIRES_REVIEW":
            review_count += 1
        if match.decision_state == "INSUFFICIENT_INFORMATION":
            insufficient_count += 1

        if exp_state == "SUPPRESSED":
            suppression_total += 1
            if match.decision_state == "SUPPRESSED" and not match.is_conflict:
                suppression_correct += 1

        pred_conflict = bool(match.is_conflict)
        if exp_conflict and pred_conflict:
            bucket["tp"] += 1
        elif not exp_conflict and pred_conflict:
            bucket["fp"] += 1
        elif exp_conflict and not pred_conflict:
            bucket["fn"] += 1
        else:
            bucket["tn"] += 1

    cpu_s = time.process_time() - cpu_t0
    wall_s = time.perf_counter() - wall_t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total_n = len(cases_and_expected)
    all_tp = sum(b["tp"] for b in per_cat.values())
    all_fp = sum(b["fp"] for b in per_cat.values())
    all_fn = sum(b["fn"] for b in per_cat.values())
    all_tn = sum(b["tn"] for b in per_cat.values())
    precision = all_tp / max(1, all_tp + all_fp)
    recall = all_tp / max(1, all_tp + all_fn)
    f1 = (2 * precision * recall) / max(1e-9, precision + recall)
    suppression_acc = suppression_correct / max(1, suppression_total)

    print(
        f"\n[2E.2.3 Synthetic Benchmark] N={total_n} cases | "
        f"Precision={precision:.3f} Recall={recall:.3f} F1={f1:.3f} "
        f"FP={all_fp} FN={all_fn} SuppressionAcc={suppression_acc:.3f} "
        f"ReviewRate={review_count/total_n:.3f} InsuffRate={insufficient_count/total_n:.3f} "
        f"Wall={wall_s*1000:.1f}ms CPU={cpu_s*1000:.1f}ms PeakRAM={peak_bytes/1024:.1f}KiB"
    )
    for cat, counts in sorted(per_cat.items()):
        c_prec = counts["tp"] / max(1, counts["tp"] + counts["fp"]) if (counts["tp"] + counts["fp"]) else 1.0
        c_rec = counts["tp"] / max(1, counts["tp"] + counts["fn"]) if (counts["tp"] + counts["fn"]) else 1.0
        print(f"  - {cat}: {counts} precision={c_prec:.3f} recall={c_rec:.3f}")

    assert precision == 1.0
    assert recall == 1.0
    assert all_fp == 0
    assert all_fn == 0
    assert suppression_acc == 1.0
    assert wall_s < 30.0
