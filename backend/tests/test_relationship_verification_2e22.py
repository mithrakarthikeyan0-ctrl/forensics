"""Comprehensive regression, adversarial, integrity, and benchmark tests for Milestone 2E.2.2."""

from datetime import datetime, timedelta, timezone
import sqlite3
import time
import tracemalloc
import uuid
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.relationships import (
    get_case_relationship_detail_endpoint,
    list_relationship_verifications_endpoint,
    verify_case_relationships_endpoint,
)
from app.core.database import Base, SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.conflict import (
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
    RelationshipCandidate,
    RelationshipVerification,
    install_sqlite_conflict_guards,
)
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.schemas.conflict import RelationshipVerifyRequest
from app.services.claim_extractor import create_manual_claim, verify_claim
from app.services.relationship_candidate_service import generate_relationship_candidates
from app.services.relationship_verification_service import (
    VERIFICATION_METHOD,
    VERIFICATION_VERSION,
    VerificationConfig,
    get_case_relationship_detail,
    list_relationship_verifications,
    verify_case_relationships,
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
        case_number=f"CAS-2E22-{uuid.uuid4().hex[:12]}",
        case_name=name,
        description="Milestone 2E.2.2 verification test case",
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
    source_device: str | None = None,
    sha256_hash: str | None = None,
) -> Evidence:
    digest = sha256_hash or (uuid.uuid4().hex + uuid.uuid4().hex)[:64]
    ev = Evidence(
        case_id=case.id,
        original_filename=filename,
        stored_filename=f"{uuid.uuid4().hex}_{filename}",
        file_type=file_type,
        file_size=256,
        mime_type=mime_type,
        sha256_hash=digest,
        source_device=source_device,
        processing_status="completed",
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def _add_provenance(
    db: Session,
    evidence: Evidence,
    *,
    acquisition_method: str = "forensic_copy",
    integrity_status: str = "verified",
    source_description: str | None = "Forensic acquisition",
) -> Provenance:
    prov = Provenance(
        evidence_id=evidence.id,
        acquisition_method=acquisition_method,
        source_description=source_description,
        transformation_history=[],
        integrity_status=integrity_status,
    )
    db.add(prov)
    db.commit()
    db.refresh(prov)
    return prov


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
    uncertainty_seconds: float = 1.0,
) -> TemporalObservation:
    obs = TemporalObservation(
        evidence_id=evidence.id,
        case_id=evidence.case_id,
        record_index=0,
        timestamp_raw=raw_ts,
        timestamp_type=timestamp_type,
        source_field="TEST:timestamp",
        source_identifier="TestClock",
        event_description="Synthetic temporal obs",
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


def _add_machine_claim(
    db: Session,
    evidence: Evidence,
    *,
    modality: str,
    claim_type: str,
    claim_text: str,
    subject: str | None = None,
    predicate: str | None = None,
    object_value: str | None = None,
    polarity: str = "affirmative",
    event_reference: str | None = None,
    entities_json: list[str] | None = None,
    temporal_obs: TemporalObservation | None = None,
    temporal_start_utc: datetime | None = None,
    temporal_end_utc: datetime | None = None,
    temporal_uncertainty_seconds: float | None = None,
    source_field: str = "TEST:slot",
    source_location_key: str | None = None,
    source_location: dict | None = None,
    extraction_confidence: float | None = 0.9,
    verification_status: str = "UNVERIFIED",
    is_superseded: bool = False,
) -> EvidenceClaim:
    c = EvidenceClaim(
        case_id=evidence.case_id,
        evidence_id=evidence.id,
        temporal_observation_id=temporal_obs.id if temporal_obs else None,
        claim_origin="machine_extracted",
        modality=modality,
        claim_type=claim_type,
        claim_text=claim_text,
        subject=subject,
        predicate=predicate,
        object_value=object_value,
        polarity=polarity,
        event_reference=event_reference,
        entities_json=entities_json or [],
        temporal_start_utc=temporal_start_utc,
        temporal_end_utc=temporal_end_utc,
        temporal_uncertainty_seconds=temporal_uncertainty_seconds,
        source_field=source_field,
        source_location_key=source_location_key or uuid.uuid4().hex[:8],
        source_location=source_location or {},
        extraction_method="test_deterministic_rule",
        extractor_version="test_v1",
        extraction_confidence=extraction_confidence,
        analyst_assessed_reliability=None,
        verification_status=verification_status,
        is_superseded=is_superseded,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _add_candidate(
    db: Session,
    claim_1: EvidenceClaim,
    claim_2: EvidenceClaim,
    *,
    category: str = "SHARED_ENTITY",
    signals: list[str] | None = None,
    similarity_scores: dict | None = None,
    status_val: str = "PENDING_SCREENING",
) -> RelationshipCandidate:
    a, b = (claim_1, claim_2) if claim_1.id < claim_2.id else (claim_2, claim_1)
    cand = RelationshipCandidate(
        case_id=a.case_id,
        source_claim_id=a.id,
        target_claim_id=b.id,
        canonical_claim_a_id=a.id,
        canonical_claim_b_id=b.id,
        evidence_a_id=a.evidence_id,
        evidence_b_id=b.evidence_id,
        candidate_category=category,
        candidate_status=status_val,
        retrieval_signals=signals or [category if category != "MULTIPLE_SIGNALS" else "SHARED_ENTITY"],
        similarity_scores=similarity_scores or {},
        temporal_compatibility={},
        priority_score=0.75,
        generation_method="test_candidate",
        generator_version="v1",
        selection_explanation="Test candidate pair",
        limitations_and_gaps=[],
    )
    db.add(cand)
    db.commit()
    db.refresh(cand)
    return cand


def test_1_same_event_verified(db_session: Session):
    """1. Two claims describing the same event with shared event reference and compatible time verify as SAME_EVENT."""
    case = _new_case(db_session, "1 Same Event")
    ev1 = _new_evidence(db_session, case, "door.log", "LOG", "text/plain")
    ev2 = _new_evidence(db_session, case, "sensor.log", "LOG", "text/plain")
    _add_provenance(db_session, ev1)
    _add_provenance(db_session, ev2)

    t0 = datetime(2025, 9, 1, 10, 0, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(db_session, ev1, raw_ts="2025-09-01T10:00:00Z", utc_dt=t0, aligned_dt=t0)
    obs2 = _add_temporal_obs(db_session, ev2, raw_ts="2025-09-01T10:00:04Z", utc_dt=t0 + timedelta(seconds=4), aligned_dt=t0 + timedelta(seconds=4))

    c1 = _add_machine_claim(
        db_session, ev1, modality="log_record", claim_type="log_event",
        claim_text="Door controller logged badge-401 entry at Vault East.",
        subject="badge-401", event_reference="vault_entry_0901",
        entities_json=["badge-401"], temporal_obs=obs1, source_location={"location": "Vault East"},
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="log_record", claim_type="log_event",
        claim_text="Optical sensor logged badge-401 entry at Vault East.",
        subject="badge-401", event_reference="vault_entry_0901",
        entities_json=["badge-401"], temporal_obs=obs2, source_location={"location": "Vault East"},
    )
    cand = _add_candidate(db_session, c1, c2, category="MULTIPLE_SIGNALS", signals=["SHARED_ENTITY", "TEMPORAL_PROXIMITY"])

    res = verify_case_relationships(db_session, case.id)
    assert res["verified_count"] == 1
    assert res["newly_created_relationships"] == 1
    ver = res["verifications"][0]
    assert ver.decision_status == "VERIFIED"
    assert ver.relationship_type == "SAME_EVENT"
    assert ver.relationship_id is not None
    assert ver.candidate_id == cand.id
    assert ver.verification_method == VERIFICATION_METHOD
    assert ver.verification_version == VERIFICATION_VERSION
    db_session.refresh(cand)
    assert cand.candidate_status == "PROMOTED_TO_RELATIONSHIP"
    assert db_session.query(ConflictAssessment).filter_by(case_id=case.id).count() == 0


def test_2_different_events_similar_wording_rejected(db_session: Session):
    """2. Adversarial: Superficially similar wording describing different events/times/locations is REJECTED, never SAME_EVENT."""
    case = _new_case(db_session, "2 Adversarial Similar Wording")
    ev1 = _new_evidence(db_session, case, "shift_am.log", "LOG")
    ev2 = _new_evidence(db_session, case, "shift_pm.log", "LOG")

    t_am = datetime(2025, 9, 2, 8, 0, 0, tzinfo=timezone.utc)
    t_pm = datetime(2025, 9, 2, 20, 0, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(db_session, ev1, raw_ts="2025-09-02T08:00:00Z", utc_dt=t_am, aligned_dt=t_am)
    obs2 = _add_temporal_obs(db_session, ev2, raw_ts="2025-09-02T20:00:00Z", utc_dt=t_pm, aligned_dt=t_pm)

    c1 = _add_machine_claim(
        db_session, ev1, modality="log_record", claim_type="log_event",
        claim_text="Operator unlocked Server Room A backup terminal panel.",
        event_reference="morning_shift_ops", temporal_obs=obs1,
        source_location={"location": "Server Room A"},
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="log_record", claim_type="log_event",
        claim_text="Operator unlocked Server Room B backup terminal panel.",
        event_reference="evening_shift_ops", temporal_obs=obs2,
        source_location={"location": "Server Room B"},
    )
    _add_candidate(db_session, c1, c2, category="TEXT_SIMILARITY", signals=["TEXT_SIMILARITY"], similarity_scores={"text_cosine": 0.94})

    res = verify_case_relationships(
        db_session, case.id, config=VerificationConfig(proposed_relationship_type="SAME_EVENT")
    )
    assert res["verified_count"] == 0
    assert res["rejected_count"] == 1
    assert res["verifications"][0].decision_status == "REJECTED"
    assert res["verifications"][0].relationship_type is None
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count() == 0


def test_3_same_entity_in_unrelated_events(db_session: Session):
    """3. Shared non-generic entity across distinct events verifies as SAME_ENTITY, NOT SAME_EVENT."""
    case = _new_case(db_session, "3 Same Entity Unrelated Events")
    ev1 = _new_evidence(db_session, case, "gate_north.log", "LOG")
    ev2 = _new_evidence(db_session, case, "gate_south.log", "LOG")
    t1 = datetime(2025, 9, 3, 9, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2025, 9, 4, 21, 0, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(db_session, ev1, raw_ts=t1.isoformat(), utc_dt=t1, aligned_dt=t1)
    obs2 = _add_temporal_obs(db_session, ev2, raw_ts=t2.isoformat(), utc_dt=t2, aligned_dt=t2)

    c1 = _add_machine_claim(
        db_session, ev1, modality="log_record", claim_type="log_event",
        claim_text="Badge #B-7741 entered North Annex.", subject="badge-b-7741",
        entities_json=["badge-b-7741"], event_reference="north_annex_tuesday", temporal_obs=obs1,
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="log_record", claim_type="log_event",
        claim_text="Badge #B-7741 exited South Garage.", subject="badge-b-7741",
        entities_json=["badge-b-7741"], event_reference="south_garage_wednesday", temporal_obs=obs2,
    )
    _add_candidate(db_session, c1, c2, category="SHARED_ENTITY", signals=["SHARED_ENTITY"])

    res = verify_case_relationships(db_session, case.id)
    assert res["verified_count"] == 1
    ver = res["verifications"][0]
    assert ver.relationship_type == "SAME_ENTITY"


def test_4_same_device_across_different_evidence_records(db_session: Session):
    """4. Matching specific device identity across separate evidence records verifies as SAME_DEVICE."""
    case = _new_case(db_session, "4 Same Device")
    ev1 = _new_evidence(db_session, case, "frame1.jpg", "IMAGE", "image/jpeg", source_device="Nikon D3500 SN-99412")
    ev2 = _new_evidence(db_session, case, "frame2.jpg", "IMAGE", "image/jpeg", source_device="Nikon D3500 SN-99412")
    _add_provenance(db_session, ev1, source_description="Seized Nikon D3500 SN-99412")
    _add_provenance(db_session, ev2, source_description="Seized Nikon D3500 SN-99412")

    c1 = _add_machine_claim(
        db_session, ev1, modality="image_metadata", claim_type="device_identity",
        claim_text="EXIF camera records Nikon D3500.", subject="Nikon D3500 SN-99412",
        predicate="exif_camera_make_model", object_value="Nikon D3500 SN-99412",
        entities_json=["Nikon D3500 SN-99412"],
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="image_metadata", claim_type="device_identity",
        claim_text="EXIF camera records Nikon D3500.", subject="Nikon D3500 SN-99412",
        predicate="exif_camera_make_model", object_value="Nikon D3500 SN-99412",
        entities_json=["Nikon D3500 SN-99412"],
    )
    _add_candidate(db_session, c1, c2, category="SHARED_ENTITY", signals=["SHARED_ENTITY"])

    res = verify_case_relationships(db_session, case.id)
    assert res["verified_count"] == 1
    assert res["verifications"][0].relationship_type == "SAME_DEVICE"
    assert "EXIF metadata alone is mutable" in res["verifications"][0].uncertainty_and_limitations


def test_5_compatible_cross_modal_claims(db_session: Session):
    """5. Compatible claims across distinct modalities backed by shared anchors verify as CROSS_MODAL_REFERENCE."""
    case = _new_case(db_session, "5 Cross Modal Reference")
    ev_img = _new_evidence(db_session, case, "cam_vault.jpg", "IMAGE", "image/jpeg")
    ev_log = _new_evidence(db_session, case, "vault_log.json", "LOG", "application/json")
    t0 = datetime(2025, 9, 5, 14, 30, 0, tzinfo=timezone.utc)
    obs1 = _add_temporal_obs(db_session, ev_img, raw_ts=t0.isoformat(), timestamp_type="capture_time", utc_dt=t0, aligned_dt=t0)
    obs2 = _add_temporal_obs(db_session, ev_log, raw_ts=t0.isoformat(), timestamp_type="event_time", utc_dt=t0, aligned_dt=t0)

    c_img = _add_machine_claim(
        db_session, ev_img, modality="image_metadata", claim_type="temporal_assertion",
        claim_text="Camera capture at Vault Entry.", entities_json=["cam-east-04"],
        event_reference="vault_entry_0905", temporal_obs=obs1,
    )
    c_log = _add_machine_claim(
        db_session, ev_log, modality="log_record", claim_type="log_event",
        claim_text="Log entry for Vault Entry.", entities_json=["cam-east-04"],
        event_reference="vault_entry_0905", temporal_obs=obs2,
    )
    _add_candidate(db_session, c_img, c_log, category="MULTIPLE_SIGNALS", signals=["SHARED_ENTITY", "TEMPORAL_PROXIMITY"])

    res = verify_case_relationships(db_session, case.id)
    assert res["verified_count"] == 1
    ver = res["verifications"][0]
    assert ver.relationship_type == "CROSS_MODAL_REFERENCE"
    xm = ver.verification_signals["cross_modal"]
    assert xm["is_cross_modal"] is True
    assert {xm["source_modality"], xm["target_modality"]} == {"image_metadata", "log_record"}


def test_6_contradictory_entity_attributes_requires_review(db_session: Session):
    """6. Contradictory attribute values on the same subject/predicate route cleanly to REQUIRES_REVIEW."""
    case = _new_case(db_session, "6 Contradictory Entity Attributes")
    ev1 = _new_evidence(db_session, case, "report1.pdf", "DOCUMENT", "application/pdf")
    ev2 = _new_evidence(db_session, case, "report2.pdf", "DOCUMENT", "application/pdf")

    c1 = _add_machine_claim(
        db_session, ev1, modality="document_metadata", claim_type="entity_attribute",
        claim_text="Author of exhibit-77 is Alice Vance.",
        subject="exhibit-77", predicate="metadata_author", object_value="Alice Vance",
        entities_json=["exhibit-77"],
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="document_metadata", claim_type="entity_attribute",
        claim_text="Author of exhibit-77 is Bob Mercer.",
        subject="exhibit-77", predicate="metadata_author", object_value="Bob Mercer",
        entities_json=["exhibit-77"],
    )
    _add_candidate(db_session, c1, c2, category="SHARED_ENTITY")

    res = verify_case_relationships(db_session, case.id)
    assert res["requires_review_count"] == 1
    assert res["verified_count"] == 0
    ver = res["verifications"][0]
    assert ver.decision_status == "REQUIRES_REVIEW"
    assert ver.relationship_type is None
    assert len(ver.contradictory_observations) >= 1
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count() == 0


def test_7_missing_temporal_information_does_not_falsely_reject(db_session: Session):
    """7. Missing timestamps do not trigger rejection when independent event/entity evidence supports verification."""
    case = _new_case(db_session, "7 Missing Temporal Info")
    ev1 = _new_evidence(db_session, case, "doc_a.txt")
    ev2 = _new_evidence(db_session, case, "doc_b.txt")

    c1 = _add_machine_claim(
        db_session, ev1, modality="document_metadata", claim_type="event_assertion",
        claim_text="Memo describes transaction tx-8821.",
        subject="tx-8821", entities_json=["tx-8821"], event_reference="wire_transfer_8821",
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="document_metadata", claim_type="event_assertion",
        claim_text="Ledger confirms transaction tx-8821.",
        subject="tx-8821", entities_json=["tx-8821"], event_reference="wire_transfer_8821",
    )
    _add_candidate(db_session, c1, c2, category="SHARED_ENTITY")

    res = verify_case_relationships(db_session, case.id)
    assert res["verified_count"] == 1
    ver = res["verifications"][0]
    assert ver.relationship_type == "SAME_EVENT"
    assert any("lack timestamp" in m.lower() for m in ver.missing_information)


def test_8_unknown_timezone_not_treated_as_reliable_evidence(db_session: Session):
    """8. Unknown timezone timestamps are withheld from temporal proof and yield INSUFFICIENT_INFORMATION when lacking independent identity."""
    case = _new_case(db_session, "8 Unknown Timezone")
    ev1 = _new_evidence(db_session, case, "local1.log", "LOG")
    ev2 = _new_evidence(db_session, case, "local2.log", "LOG")
    obs1 = _add_temporal_obs(
        db_session, ev1, raw_ts="2025-09-08 11:00:00",
        timezone_status="UNKNOWN", alignment_status="TIMEZONE_UNKNOWN", utc_dt=None, aligned_dt=None,
    )
    obs2 = _add_temporal_obs(
        db_session, ev2, raw_ts="2025-09-08 11:00:05",
        timezone_status="UNKNOWN", alignment_status="TIMEZONE_UNKNOWN", utc_dt=None, aligned_dt=None,
    )
    c1 = _add_machine_claim(
        db_session, ev1, modality="log_record", claim_type="temporal_assertion",
        claim_text="Log line at ambiguous local time 11:00:00.", temporal_obs=obs1,
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="log_record", claim_type="temporal_assertion",
        claim_text="Second log line at ambiguous local time 11:00:05.", temporal_obs=obs2,
    )
    _add_candidate(db_session, c1, c2, category="TEMPORAL_PROXIMITY", signals=["TEMPORAL_PROXIMITY"])

    res = verify_case_relationships(db_session, case.id)
    assert res["insufficient_information_count"] == 1
    assert res["verified_count"] == 0
    ver = res["verifications"][0]
    assert ver.verification_signals["temporal"]["has_unreliable_timestamp"] is True
    assert ver.verification_signals["temporal"]["source_temporal"]["raw_timestamp"] == "2025-09-08 11:00:00"
    assert ver.verification_signals["temporal"]["source_temporal"]["aligned_utc"] is None


def test_9_and_10_overlapping_uncertainty_and_non_overlapping_rejection(db_session: Session):
    """9 & 10. Overlapping uncertainty intervals verify compatible context; non-overlapping reliable intervals reject SAME_EVENT."""
    case = _new_case(db_session, "9 & 10 Temporal Intervals")
    ev1 = _new_evidence(db_session, case, "cam1.jpg", "IMAGE", "image/jpeg")
    ev2 = _new_evidence(db_session, case, "cam2.jpg", "IMAGE", "image/jpeg")
    ev3 = _new_evidence(db_session, case, "cam3.jpg", "IMAGE", "image/jpeg")

    t_base = datetime(2025, 9, 9, 15, 0, 0, tzinfo=timezone.utc)
    # Overlapping uncertainty: 15:00:00 ± 15s and 15:00:20 ± 10s overlap!
    obs_ov_a = _add_temporal_obs(
        db_session, ev1, raw_ts="2025-09-09T15:00:00Z", utc_dt=t_base, aligned_dt=t_base,
        alignment_status="ALIGNED", uncertainty_seconds=15.0,
    )
    obs_ov_b = _add_temporal_obs(
        db_session, ev2, raw_ts="2025-09-09T15:00:20Z", utc_dt=t_base + timedelta(seconds=20),
        aligned_dt=t_base + timedelta(seconds=20), alignment_status="ALIGNED", uncertainty_seconds=10.0,
    )
    # Non-overlapping reliable: 18:00:00 ± 1s
    obs_sep = _add_temporal_obs(
        db_session, ev3, raw_ts="2025-09-09T18:00:00Z", utc_dt=t_base + timedelta(hours=3),
        aligned_dt=t_base + timedelta(hours=3), alignment_status="ALIGNED", uncertainty_seconds=1.0,
    )

    c1 = _add_machine_claim(
        db_session, ev1, modality="image_metadata", claim_type="temporal_assertion",
        claim_text="Camera shutter 1 at Atrium gate.", entities_json=["atrium-sensor"], temporal_obs=obs_ov_a,
    )
    c2 = _add_machine_claim(
        db_session, ev2, modality="image_metadata", claim_type="temporal_assertion",
        claim_text="Camera shutter 2 at Atrium gate.", entities_json=["atrium-sensor"], temporal_obs=obs_ov_b,
    )
    c3 = _add_machine_claim(
        db_session, ev3, modality="image_metadata", claim_type="temporal_assertion",
        claim_text="Camera shutter 3 hours later.", temporal_obs=obs_sep,
    )

    cand_overlap = _add_candidate(db_session, c1, c2, category="MULTIPLE_SIGNALS", signals=["SHARED_ENTITY", "TEMPORAL_PROXIMITY"])
    cand_sep = _add_candidate(db_session, c1, c3, category="TEMPORAL_PROXIMITY", signals=["TEMPORAL_PROXIMITY"])

    r_ov = verify_case_relationships(db_session, case.id, candidate_ids=[cand_overlap.id])
    assert r_ov["verified_count"] == 1
    assert r_ov["verifications"][0].relationship_type == "SAME_EVENT"
    assert r_ov["verifications"][0].verification_signals["temporal"]["intervals_overlap"] is True

    r_sep = verify_case_relationships(
        db_session,
        case.id,
        candidate_ids=[cand_sep.id],
        config=VerificationConfig(proposed_relationship_type="SAME_EVENT"),
    )
    assert r_sep["rejected_count"] == 1
    assert r_sep["verifications"][0].decision_status == "REJECTED"


def test_11_and_12_unverified_manual_and_superseded_claims(db_session: Session):
    """11 & 12. Unverified manual claims and superseded claims require review and are never promoted to EvidenceRelationship."""
    case = _new_case(db_session, "11 & 12 Manual and Superseded")
    ev1 = _new_evidence(db_session, case, "doc1.txt")
    ev2 = _new_evidence(db_session, case, "doc2.txt")

    m1 = create_manual_claim(
        db=db_session, case_id=case.id, evidence_id=ev1.id,
        claim_text="Analyst suspects badge-77 entered.", modality="manual",
        claim_type="event_assertion", investigator_attribution="Det. Mora",
        entities_json=["badge-77"], event_reference="manual_evt_77",
    )
    m2 = _add_machine_claim(
        db_session, ev2, modality="log_record", claim_type="log_event",
        claim_text="Log confirms badge-77.", entities_json=["badge-77"], event_reference="manual_evt_77",
    )
    cand_manual = _add_candidate(db_session, m1, m2, category="SHARED_ENTITY")

    r_manual = verify_case_relationships(db_session, case.id, candidate_ids=[cand_manual.id])
    assert r_manual["requires_review_count"] == 1
    assert r_manual["verified_count"] == 0
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count() == 0

    # Once manual claim is explicitly verified by analyst, verification promotes cleanly
    verify_claim(
        db=db_session, case_id=case.id, claim_id=m1.id,
        verification_status="VERIFIED_BY_ANALYST", reviewer_attribution="Lead Reviewer",
    )
    r_manual_after = verify_case_relationships(db_session, case.id, candidate_ids=[cand_manual.id])
    assert r_manual_after["verified_count"] == 1
    # Prior REQUIRES_REVIEW history row must remain preserved (is_current=False)
    hist_rows = (
        db_session.query(RelationshipVerification)
        .filter_by(case_id=case.id, candidate_id=cand_manual.id)
        .order_by(RelationshipVerification.id.asc())
        .all()
    )
    assert [h.decision_status for h in hist_rows] == ["REQUIRES_REVIEW", "VERIFIED"]
    assert hist_rows[0].is_current is False
    assert hist_rows[1].is_current is True
    assert hist_rows[0].superseded_by_verification_id == hist_rows[1].id

    # Superseded endpoint claim -> REQUIRES_REVIEW, never promoted
    c_old = _add_machine_claim(
        db_session, ev1, modality="document_metadata", claim_type="entity_attribute",
        claim_text="Old superseded claim.", entities_json=["sup-tok"], is_superseded=True,
    )
    c_cur = _add_machine_claim(
        db_session, ev2, modality="document_metadata", claim_type="entity_attribute",
        claim_text="Current claim.", entities_json=["sup-tok"],
    )
    cand_sup = _add_candidate(db_session, c_old, c_cur, category="SHARED_ENTITY")
    r_sup = verify_case_relationships(db_session, case.id, candidate_ids=[cand_sup.id])
    assert r_sup["requires_review_count"] == 1
    assert r_sup["verified_count"] == 0


def test_13_and_14_missing_vs_contradictory_provenance(db_session: Session):
    """13 & 14. Missing provenance does not cause false tampering/conflict; contradictory provenance forces REQUIRES_REVIEW."""
    case = _new_case(db_session, "13 & 14 Provenance")
    ev_no_prov_1 = _new_evidence(db_session, case, "noprov1.log", "LOG")
    ev_no_prov_2 = _new_evidence(db_session, case, "noprov2.log", "LOG")

    c1 = _add_machine_claim(
        db_session, ev_no_prov_1, modality="log_record", claim_type="log_event",
        claim_text="Entity ent-99 without provenance.", entities_json=["ent-99"],
    )
    c2 = _add_machine_claim(
        db_session, ev_no_prov_2, modality="log_record", claim_type="log_event",
        claim_text="Entity ent-99 without provenance.", entities_json=["ent-99"],
    )
    cand_missing_prov = _add_candidate(db_session, c1, c2, category="SHARED_ENTITY")
    res_miss = verify_case_relationships(db_session, case.id, candidate_ids=[cand_missing_prov.id])
    assert res_miss["verified_count"] == 1
    assert any("missing provenance is not tampering" in m for m in res_miss["verifications"][0].missing_information)

    # Contradictory provenance: identical SHA-256 claims conflicting source_device + failed integrity
    shared_digest = "ab" * 32
    ev_bad_1 = _new_evidence(db_session, case, "copy1.jpg", "IMAGE", "image/jpeg", source_device="Canon EOS R5", sha256_hash=shared_digest)
    ev_bad_2 = _new_evidence(db_session, case, "copy2.jpg", "IMAGE", "image/jpeg", source_device="Nikon Z8", sha256_hash=shared_digest)
    _add_provenance(db_session, ev_bad_1, integrity_status="verified")
    _add_provenance(db_session, ev_bad_2, integrity_status="failed")

    cb1 = _add_machine_claim(db_session, ev_bad_1, modality="image_metadata", claim_type="device_identity", claim_text="Camera claim 1.", entities_json=["copy-ref"])
    cb2 = _add_machine_claim(db_session, ev_bad_2, modality="image_metadata", claim_type="device_identity", claim_text="Camera claim 2.", entities_json=["copy-ref"])
    cand_bad = _add_candidate(db_session, cb1, cb2, category="SHARED_ENTITY")
    res_bad = verify_case_relationships(db_session, case.id, candidate_ids=[cand_bad.id])
    assert res_bad["requires_review_count"] == 1
    assert res_bad["verifications"][0].decision_status == "REQUIRES_REVIEW"
    assert len(res_bad["verifications"][0].contradictory_observations) >= 1


def test_15_16_17_embedding_similarity_only_yields_insufficient_information(db_session: Session):
    """15, 16 & 17. CLIP visual or MiniLM text similarity without independent deterministic support returns INSUFFICIENT_INFORMATION."""
    case = _new_case(db_session, "15-17 Similarity Alone Insufficient")
    ev_i1 = _new_evidence(db_session, case, "img1.jpg", "IMAGE", "image/jpeg")
    ev_i2 = _new_evidence(db_session, case, "img2.jpg", "IMAGE", "image/jpeg")
    ev_t1 = _new_evidence(db_session, case, "doc1.txt")
    ev_t2 = _new_evidence(db_session, case, "doc2.txt")

    ci1 = _add_machine_claim(db_session, ev_i1, modality="image_visual", claim_type="event_assertion", claim_text="Corridor photo A.")
    ci2 = _add_machine_claim(db_session, ev_i2, modality="image_visual", claim_type="event_assertion", claim_text="Corridor photo B.")
    ct1 = _add_machine_claim(db_session, ev_t1, modality="document", claim_type="event_assertion", claim_text="Warehouse inspection note.")
    ct2 = _add_machine_claim(db_session, ev_t2, modality="document", claim_type="event_assertion", claim_text="Storage inventory observation.")

    cand_clip = _add_candidate(db_session, ci1, ci2, category="VISUAL_SIMILARITY", signals=["VISUAL_SIMILARITY"], similarity_scores={"visual_cosine": 0.96})
    cand_minilm = _add_candidate(db_session, ct1, ct2, category="TEXT_SIMILARITY", signals=["TEXT_SIMILARITY"], similarity_scores={"text_cosine": 0.92})

    res = verify_case_relationships(db_session, case.id)
    assert res["insufficient_information_count"] == 2
    assert res["verified_count"] == 0
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case.id).count() == 0
    for v in res["verifications"]:
        assert v.decision_status == "INSUFFICIENT_INFORMATION"
        assert v.relationship_id is None


def test_18_to_23_idempotency_isolation_duplicate_analyst_and_confidence_preservation(db_session: Session):
    """18-23. Repeated runs are idempotent, cross-case candidates/claims rejected, duplicates blocked, analyst decisions & claim confidences preserved."""
    case_a = _new_case(db_session, "18-23 Case A")
    case_b = _new_case(db_session, "18-23 Case B")
    ev_a1 = _new_evidence(db_session, case_a, "a1.log", "LOG")
    ev_a2 = _new_evidence(db_session, case_a, "a2.log", "LOG")
    ev_b1 = _new_evidence(db_session, case_b, "b1.log", "LOG")

    ca1 = _add_machine_claim(
        db_session, ev_a1, modality="log_record", claim_type="log_event",
        claim_text="Host alpha event.", entities_json=["host-alpha"],
        event_reference="evt_alpha_1", extraction_confidence=0.81,
    )
    ca2 = _add_machine_claim(
        db_session, ev_a2, modality="log_record", claim_type="log_event",
        claim_text="Host alpha mirror.", entities_json=["host-alpha"],
        event_reference="evt_alpha_1", extraction_confidence=0.93,
    )
    cb1 = _add_machine_claim(
        db_session, ev_b1, modality="log_record", claim_type="log_event",
        claim_text="Case B host.", entities_json=["host-beta"],
    )
    cb2 = _add_machine_claim(
        db_session, ev_b1, modality="log_record", claim_type="log_event",
        claim_text="Case B host second.", entities_json=["host-beta"],
    )

    cand_a = _add_candidate(db_session, ca1, ca2, category="SHARED_ENTITY")
    cand_b = _add_candidate(db_session, cb1, cb2, category="SHARED_ENTITY")

    # 19. Cross-case candidate_ids -> 404
    with pytest.raises(HTTPException) as exc_cross_cand:
        verify_case_relationships_endpoint(
            case_id=case_a.id,
            payload=RelationshipVerifyRequest(candidate_ids=[cand_b.id]),
            db=db_session,
        )
    assert exc_cross_cand.value.status_code == 404

    # 18. First run + repeated idempotent run
    r1 = verify_case_relationships(db_session, case_a.id)
    assert r1["verified_count"] == 1
    assert r1["newly_created_relationships"] == 1
    r2 = verify_case_relationships(db_session, case_a.id)
    assert r2["preserved_existing_decisions"] == 1
    assert r2["newly_created_relationships"] == 0
    assert db_session.query(EvidenceRelationship).filter_by(case_id=case_a.id).count() == 1
    assert db_session.query(RelationshipVerification).filter_by(case_id=case_a.id).count() == 1

    # 22. Preserve analyst decision (CONFIRMED EvidenceRelationship or DISMISSED candidate)
    rel = db_session.query(EvidenceRelationship).filter_by(case_id=case_a.id).one()
    rel.review_status = "CONFIRMED"
    db_session.commit()
    r3 = verify_case_relationships(db_session, case_a.id)
    assert r3["preserved_analyst_decisions"] == 1
    db_session.refresh(rel)
    assert rel.review_status == "CONFIRMED"

    # 23. Claim extraction_confidence & verification_status untouched
    db_session.refresh(ca1)
    db_session.refresh(ca2)
    assert ca1.extraction_confidence == pytest.approx(0.81)
    assert ca2.extraction_confidence == pytest.approx(0.93)
    assert ca1.verification_status == "UNVERIFIED"

    # 20 & 21. Cross-case claim/evidence substitution blocked by ORM & raw SQL triggers
    bad_ver = RelationshipVerification(
        case_id=case_a.id,
        source_claim_id=ca1.id,
        target_claim_id=cb1.id,
        canonical_claim_a_id=min(ca1.id, cb1.id),
        canonical_claim_b_id=max(ca1.id, cb1.id),
        evidence_a_id=ev_a1.id if ca1.id < cb1.id else ev_b1.id,
        evidence_b_id=ev_b1.id if ca1.id < cb1.id else ev_a1.id,
        decision_status="INSUFFICIENT_INFORMATION",
        relationship_type=None,
        verification_signals={},
        supporting_observations=[],
        contradictory_observations=[],
        missing_information=[],
        decision_rationale="cross case test",
        uncertainty_and_limitations="none",
        verification_method="test",
        verification_version="v1",
    )
    db_session.add(bad_ver)
    with pytest.raises(ValueError, match="Cross-case verification forbidden"):
        db_session.flush()
    db_session.rollback()

    # Raw SQL trigger blocks wrong-case candidate_id or mismatched decision/type
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO relationship_verifications (
                    case_id, candidate_id, relationship_id,
                    source_claim_id, target_claim_id, canonical_claim_a_id, canonical_claim_b_id,
                    evidence_a_id, evidence_b_id, decision_status, relationship_type,
                    verification_signals, supporting_observations, contradictory_observations, missing_information,
                    decision_rationale, uncertainty_and_limitations, verification_method, verification_version,
                    is_current, analyst_decision_preserved, decided_at
                ) VALUES (
                    :cid, :bad_cand, NULL, :s_id, :t_id, :a_id, :b_id, :eva, :evb,
                    'VERIFIED', 'SAME_EVENT', '{}', '[]', '[]', '[]', 'bypass', 'none', 'raw', 'v1',
                    1, 0, CURRENT_TIMESTAMP
                )
                """
            ),
            {
                "cid": case_a.id,
                "bad_cand": cand_b.id,
                "s_id": min(ca1.id, ca2.id),
                "t_id": max(ca1.id, ca2.id),
                "a_id": min(ca1.id, ca2.id),
                "b_id": max(ca1.id, ca2.id),
                "eva": ev_a1.id if ca1.id < ca2.id else ev_a2.id,
                "evb": ev_a2.id if ca1.id < ca2.id else ev_a1.id,
            },
        )
        db_session.flush()
    db_session.rollback()


def test_24_existing_database_migration_and_sqlite_integrity(tmp_path):
    """24. Initializing RelationshipVerification on an existing pre-2E.2.2 SQLite DB preserves all data and installs triggers."""
    legacy_db_path = tmp_path / "pre_2e22_existing.db"
    eng = create_engine(
        f"sqlite:///{legacy_db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        # Build all tables EXCEPT relationship_verifications to simulate existing 2E.2.1 DB
        pre_tables = [
            t for name, t in Base.metadata.tables.items() if name != "relationship_verifications"
        ]
        Base.metadata.create_all(bind=eng, tables=pre_tables)
        with eng.begin() as conn:
            install_sqlite_conflict_guards(conn)
            conn.execute(
                text(
                    "INSERT INTO cases (id, case_number, case_name, status, created_at, updated_at) "
                    "VALUES (1, 'LEGACY-1', 'Existing DB', 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO evidence (id, case_id, original_filename, stored_filename, file_type, file_size, mime_type, sha256_hash, processing_status, uploaded_at) "
                    "VALUES (1, 1, 'f1.txt', 's1.txt', 'DOCUMENT', 10, 'text/plain', 'aa', 'completed', CURRENT_TIMESTAMP)"
                )
            )

        # Now run full metadata create + guard installation cleanly
        Base.metadata.create_all(bind=eng)
        with eng.begin() as conn:
            install_sqlite_conflict_guards(conn)

        raw = sqlite3.connect(legacy_db_path)
        try:
            assert raw.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert raw.execute("PRAGMA foreign_key_check").fetchall() == []
            triggers = {
                r[0]
                for r in raw.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
            }
            assert {"trg_ver_integrity_ins", "trg_ver_integrity_upd"}.issubset(triggers)
            assert raw.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 1
        finally:
            raw.close()
    finally:
        eng.dispose()


def test_25_empty_candidate_sets_and_api_routes(db_session: Session):
    """25. Empty candidate sets and API GET/POST routes behave safely with strict case isolation."""
    empty_case = _new_case(db_session, "25 Empty Candidates")

    paths = app.openapi()["paths"]
    for prefix in ("/api", "/api/v1"):
        for suffix, method in (
            ("/cases/{case_id}/relationships/verify", "post"),
            ("/cases/{case_id}/relationships/verification", "get"),
            ("/cases/{case_id}/relationships/{relationship_id}", "get"),
        ):
            assert f"{prefix}{suffix}" in paths
            assert method in paths[f"{prefix}{suffix}"]

    res = verify_case_relationships_endpoint(case_id=empty_case.id, payload=None, db=db_session)
    assert res.evaluated_candidates_count == 0
    assert res.verified_count == 0
    assert res.verifications == []

    list_res = list_relationship_verifications_endpoint(case_id=empty_case.id, db=db_session)
    assert list_res.total == 0
    assert list_res.items == []

    with pytest.raises(HTTPException) as exc_missing_case:
        verify_case_relationships_endpoint(case_id=99999999, payload=None, db=db_session)
    assert exc_missing_case.value.status_code == 404

    with pytest.raises(HTTPException) as exc_missing_rel:
        get_case_relationship_detail_endpoint(case_id=empty_case.id, relationship_id=99999999, db=db_session)
    assert exc_missing_rel.value.status_code == 404


def test_phase7_synthetic_relationship_verification_benchmark(db_session: Session):
    """Phase 7: Labelled synthetic benchmark separated strictly by case (precision, recall, FP/FN, latency, RAM)."""
    scenarios: list[tuple[str, str, str | None]] = []

    def _run_case_pair(case_obj: Case, c1: EvidenceClaim, c2: EvidenceClaim, expected_status: str, expected_type: str | None):
        generate_relationship_candidates(db_session, case_obj.id)
        out = verify_case_relationships(db_session, case_obj.id)
        assert out["evaluated_candidates_count"] >= 1
        # Select primary non-trivial candidate
        ver = out["verifications"][0]
        return (expected_status, expected_type, ver.decision_status, ver.relationship_type)

    results_matrix = []
    tracemalloc.start()
    t_start = time.perf_counter()

    # 1. SAME_EVENT (2 labelled cases)
    for idx in range(2):
        c = _new_case(db_session, f"BM SameEvent {idx}")
        e1 = _new_evidence(db_session, c, f"se1_{idx}.log", "LOG")
        e2 = _new_evidence(db_session, c, f"se2_{idx}.log", "LOG")
        t0 = datetime(2025, 10, 1 + idx, 9, 0, 0, tzinfo=timezone.utc)
        o1 = _add_temporal_obs(db_session, e1, raw_ts=t0.isoformat(), utc_dt=t0, aligned_dt=t0)
        o2 = _add_temporal_obs(db_session, e2, raw_ts=t0.isoformat(), utc_dt=t0, aligned_dt=t0)
        cl1 = _add_machine_claim(db_session, e1, modality="log_record", claim_type="log_event", claim_text=f"Vault breach {idx}", entities_json=[f"alarm-{idx}"], event_reference=f"evt_se_{idx}", temporal_obs=o1)
        cl2 = _add_machine_claim(db_session, e2, modality="log_record", claim_type="log_event", claim_text=f"Sensor trigger {idx}", entities_json=[f"alarm-{idx}"], event_reference=f"evt_se_{idx}", temporal_obs=o2)
        results_matrix.append(_run_case_pair(c, cl1, cl2, "VERIFIED", "SAME_EVENT"))

    # 2. SAME_ENTITY (2 labelled cases)
    for idx in range(2):
        c = _new_case(db_session, f"BM SameEntity {idx}")
        e1 = _new_evidence(db_session, c, f"sen1_{idx}.txt")
        e2 = _new_evidence(db_session, c, f"sen2_{idx}.txt")
        cl1 = _add_machine_claim(db_session, e1, modality="document_metadata", claim_type="entity_attribute", claim_text="Entry 1", entities_json=[f"suspect-id-{idx}"], event_reference=f"ev_a_{idx}")
        cl2 = _add_machine_claim(db_session, e2, modality="document_metadata", claim_type="entity_attribute", claim_text="Entry 2", entities_json=[f"suspect-id-{idx}"], event_reference=f"ev_b_{idx}")
        results_matrix.append(_run_case_pair(c, cl1, cl2, "VERIFIED", "SAME_ENTITY"))

    # 3. SAME_DEVICE (2 labelled cases)
    for idx in range(2):
        c = _new_case(db_session, f"BM SameDevice {idx}")
        e1 = _new_evidence(db_session, c, f"sd1_{idx}.jpg", "IMAGE", "image/jpeg", source_device=f"BodyCam-{idx}-SN88")
        e2 = _new_evidence(db_session, c, f"sd2_{idx}.jpg", "IMAGE", "image/jpeg", source_device=f"BodyCam-{idx}-SN88")
        cl1 = _add_machine_claim(db_session, e1, modality="image_metadata", claim_type="device_identity", claim_text="Cam header 1", entities_json=[f"BodyCam-{idx}-SN88"])
        cl2 = _add_machine_claim(db_session, e2, modality="image_metadata", claim_type="device_identity", claim_text="Cam header 2", entities_json=[f"BodyCam-{idx}-SN88"])
        results_matrix.append(_run_case_pair(c, cl1, cl2, "VERIFIED", "SAME_DEVICE"))

    # 4. CAUSAL_SEQUENCE (2 labelled cases)
    for idx in range(2):
        c = _new_case(db_session, f"BM Causal {idx}")
        e1 = _new_evidence(db_session, c, f"cs1_{idx}.log", "LOG")
        e2 = _new_evidence(db_session, c, f"cs2_{idx}.log", "LOG")
        t1 = datetime(2025, 10, 5 + idx, 10, 0, 0, tzinfo=timezone.utc)
        t2 = t1 + timedelta(seconds=120)
        o1 = _add_temporal_obs(db_session, e1, raw_ts=t1.isoformat(), utc_dt=t1, aligned_dt=t1)
        o2 = _add_temporal_obs(db_session, e2, raw_ts=t2.isoformat(), utc_dt=t2, aligned_dt=t2)
        cl1 = _add_machine_claim(db_session, e1, modality="log_record", claim_type="log_event", claim_text="Terminal unlocked vault door", entities_json=[f"ctrl-{idx}"], temporal_obs=o1)
        cl2 = _add_machine_claim(db_session, e2, modality="log_record", claim_type="log_event", claim_text="Silent alarm subsequently triggered on panel", entities_json=[f"ctrl-{idx}"], temporal_obs=o2)
        results_matrix.append(_run_case_pair(c, cl1, cl2, "VERIFIED", "CAUSAL_SEQUENCE"))

    # 5. CROSS_MODAL_REFERENCE (2 labelled cases)
    for idx in range(2):
        c = _new_case(db_session, f"BM CrossModal {idx}")
        e1 = _new_evidence(db_session, c, f"xm1_{idx}.jpg", "IMAGE", "image/jpeg")
        e2 = _new_evidence(db_session, c, f"xm2_{idx}.log", "LOG")
        t0 = datetime(2025, 10, 8 + idx, 14, 0, 0, tzinfo=timezone.utc)
        o1 = _add_temporal_obs(db_session, e1, raw_ts=t0.isoformat(), timestamp_type="capture_time", utc_dt=t0, aligned_dt=t0)
        o2 = _add_temporal_obs(db_session, e2, raw_ts=t0.isoformat(), timestamp_type="event_time", utc_dt=t0, aligned_dt=t0)
        cl1 = _add_machine_claim(db_session, e1, modality="image_metadata", claim_type="temporal_assertion", claim_text="Image capture", entities_json=[f"lobby-node-{idx}"], event_reference=f"xm_evt_{idx}", temporal_obs=o1)
        cl2 = _add_machine_claim(db_session, e2, modality="log_record", claim_type="log_event", claim_text="Log event", entities_json=[f"lobby-node-{idx}"], event_reference=f"xm_evt_{idx}", temporal_obs=o2)
        results_matrix.append(_run_case_pair(c, cl1, cl2, "VERIFIED", "CROSS_MODAL_REFERENCE"))

    # 6. Unrelated superficially similar claims (2 labelled cases -> expected REJECTED)
    for idx in range(2):
        c = _new_case(db_session, f"BM Unrelated Similar {idx}")
        e1 = _new_evidence(db_session, c, f"us1_{idx}.log", "LOG")
        e2 = _new_evidence(db_session, c, f"us2_{idx}.log", "LOG")
        t1 = datetime(2025, 10, 10 + idx, 8, 0, 0, tzinfo=timezone.utc)
        t2 = t1 + timedelta(hours=10)
        o1 = _add_temporal_obs(db_session, e1, raw_ts=t1.isoformat(), utc_dt=t1, aligned_dt=t1)
        o2 = _add_temporal_obs(db_session, e2, raw_ts=t2.isoformat(), utc_dt=t2, aligned_dt=t2)
        cl1 = _add_machine_claim(db_session, e1, modality="log_record", claim_type="log_event", claim_text="Routine terminal panel unlocked in Server Room A", event_reference=f"routine_am_{idx}", temporal_obs=o1, source_location={"location": "Server Room A"})
        cl2 = _add_machine_claim(db_session, e2, modality="log_record", claim_type="log_event", claim_text="Routine terminal panel unlocked in Server Room B", event_reference=f"routine_pm_{idx}", temporal_obs=o2, source_location={"location": "Server Room B"})
        _add_candidate(db_session, cl1, cl2, category="TEXT_SIMILARITY", signals=["TEXT_SIMILARITY"], similarity_scores={"text_cosine": 0.91})
        out = verify_case_relationships(db_session, c.id, config=VerificationConfig(proposed_relationship_type="SAME_EVENT"))
        v = out["verifications"][0]
        results_matrix.append(("REJECTED", None, v.decision_status, v.relationship_type))

    # 7. Ambiguous cases (2 labelled cases -> expected REQUIRES_REVIEW)
    for idx in range(2):
        c = _new_case(db_session, f"BM Ambiguous {idx}")
        e1 = _new_evidence(db_session, c, f"amb1_{idx}.txt")
        e2 = _new_evidence(db_session, c, f"amb2_{idx}.txt")
        cl1 = _add_machine_claim(db_session, e1, modality="document_metadata", claim_type="entity_attribute", claim_text="Owner Alice", subject=f"token-{idx}", predicate="device_serial", object_value="SN-100", entities_json=[f"token-{idx}"])
        cl2 = _add_machine_claim(db_session, e2, modality="document_metadata", claim_type="entity_attribute", claim_text="Owner Bob", subject=f"token-{idx}", predicate="device_serial", object_value="SN-200", entities_json=[f"token-{idx}"])
        results_matrix.append(_run_case_pair(c, cl1, cl2, "REQUIRES_REVIEW", None))

    # 8. Insufficient-information cases (2 labelled cases -> expected INSUFFICIENT_INFORMATION)
    for idx in range(2):
        c = _new_case(db_session, f"BM Insufficient {idx}")
        e1 = _new_evidence(db_session, c, f"ins1_{idx}.jpg", "IMAGE", "image/jpeg")
        e2 = _new_evidence(db_session, c, f"ins2_{idx}.jpg", "IMAGE", "image/jpeg")
        cl1 = _add_machine_claim(db_session, e1, modality="image_visual", claim_type="event_assertion", claim_text="Hallway image 1")
        cl2 = _add_machine_claim(db_session, e2, modality="image_visual", claim_type="event_assertion", claim_text="Hallway image 2")
        _add_candidate(db_session, cl1, cl2, category="VISUAL_SIMILARITY", signals=["VISUAL_SIMILARITY"], similarity_scores={"visual_cosine": 0.93})
        out = verify_case_relationships(db_session, c.id)
        v = out["verifications"][0]
        results_matrix.append(("INSUFFICIENT_INFORMATION", None, v.decision_status, v.relationship_type))

    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    _, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total_n = len(results_matrix)
    false_positives = sum(
        1 for exp_st, _, got_st, _ in results_matrix if exp_st != "VERIFIED" and got_st == "VERIFIED"
    )
    false_negatives = sum(
        1 for exp_st, exp_tp, got_st, got_tp in results_matrix
        if exp_st == "VERIFIED" and (got_st != "VERIFIED" or got_tp != exp_tp)
    )
    review_count = sum(1 for _, _, got_st, _ in results_matrix if got_st == "REQUIRES_REVIEW")
    insuff_count = sum(1 for _, _, got_st, _ in results_matrix if got_st == "INSUFFICIENT_INFORMATION")

    assert total_n == 16
    assert false_positives == 0
    assert false_negatives == 0

    for rel_tp in ("SAME_EVENT", "SAME_ENTITY", "SAME_DEVICE", "CAUSAL_SEQUENCE", "CROSS_MODAL_REFERENCE"):
        tp = sum(1 for es, et, gs, gt in results_matrix if es == "VERIFIED" and et == rel_tp and gs == "VERIFIED" and gt == rel_tp)
        fp = sum(1 for es, et, gs, gt in results_matrix if gs == "VERIFIED" and gt == rel_tp and not (es == "VERIFIED" and et == rel_tp))
        fn = sum(1 for es, et, gs, gt in results_matrix if es == "VERIFIED" and et == rel_tp and not (gs == "VERIFIED" and gt == rel_tp))
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        print(f"BENCHMARK_CAT[{rel_tp}] tp={tp} fp={fp} fn={fn} precision={prec:.3f} recall={rec:.3f}")

    print(
        f"BENCHMARK_SUMMARY total={total_n} fp_rate={false_positives/total_n:.3f} "
        f"fn_rate={false_negatives/total_n:.3f} review_rate={review_count/total_n:.3f} "
        f"insufficient_rate={insuff_count/total_n:.3f} elapsed_ms={elapsed_ms:.2f} "
        f"peak_traced_kib={peak_mem_bytes / 1024.0:.1f}"
    )
