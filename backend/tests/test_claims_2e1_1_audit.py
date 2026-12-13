"""Focused regression tests for Milestone 2E.1.1 — Forensic Integrity Hardening Audit."""

import io
import sqlite3
from datetime import datetime, timezone
import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.claims import (
    create_manual_claim_endpoint,
    get_case_claim_endpoint,
    list_case_claims_endpoint,
    verify_case_claim_endpoint,
)
from app.core.database import Base, SessionLocal, init_db
from app.main import app
from app.models.case import Case
from app.models.conflict import ConflictAssessment, EvidenceClaim, EvidenceRelationship
from app.models.processing_log import ProcessingLog
from app.models.temporal import TemporalObservation
from app.schemas.case import CaseCreate
from app.schemas.conflict import ClaimVerificationUpdate, ManualClaimCreate
from app.services.claim_extractor import (
    CLAIM_EXTRACTOR_VERSION,
    create_manual_claim,
    extract_evidence_claims,
)
from app.services.ingestion import ingest_evidence_file


@pytest.fixture(scope="module")
def db_session():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _new_case(db: Session, suffix: str) -> Case:
    ts = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
    return create_case(
        case_in=CaseCreate(
            case_name=f"Audit 2E1.1 {suffix}",
            case_number=f"CAS-AUD-{suffix}-{ts}",
            description="Milestone 2E.1.1 hardening audit tests.",
        ),
        db=db,
    )


def _ingest_log(db: Session, case_id: int, name: str, text_body: str):
    return ingest_evidence_file(
        db=db,
        case_id=case_id,
        upload_file=UploadFile(
            file=io.BytesIO(text_body.encode("utf-8")),
            filename=name,
            headers={"content-type": "text/plain"},
        ),
        acquisition_method="audit_test",
        source_device=f"dev-{name}",
    )


# =============================================================================
# 1. MANUAL CLAIM VERIFICATION SEMANTICS & ATTRIBUTION DISTINCTION
# =============================================================================


def test_manual_claim_verification_semantics_and_explicit_verify(db_session: Session):
    case_a = _new_case(db_session, "VER-A")
    case_b = _new_case(db_session, "VER-B")
    ev_a = _ingest_log(db_session, case_a.id, "ver_a.log", "2025-09-01T10:00:00Z boot")

    # Calling service without explicit reliability must leave it None and verification UNVERIFIED
    m_service = create_manual_claim(
        db=db_session,
        case_id=case_a.id,
        evidence_id=ev_a.id,
        claim_text="Custodian verbally claimed drive was wiped on Aug 30.",
        modality="manual",
        claim_type="event_assertion",
        investigator_attribution="Inspector A. Kim",
    )
    assert m_service.verification_status == "UNVERIFIED"
    assert m_service.extraction_confidence is None
    assert m_service.analyst_assessed_reliability is None
    assert m_service.confidence_score is None
    assert m_service.source_location["attribution_kind"] == "self_reported_text"
    assert m_service.source_location["identity_authenticated"] is False

    # Schema rejects attempts to inject verification_status or claim_origin during creation
    with pytest.raises(ValidationError):
        ManualClaimCreate(
            evidence_id=ev_a.id,
            claim_text="Attempt privilege escalation.",
            investigator_attribution="Attacker",
            verification_status="VERIFIED_BY_ANALYST",
        )
    with pytest.raises(ValidationError):
        ManualClaimCreate(
            evidence_id=ev_a.id,
            claim_text="Attempt origin spoof.",
            investigator_attribution="Attacker",
            claim_origin="machine_extracted",
        )

    # Endpoint creation defaults to UNVERIFIED, extraction_confidence=None, analyst_assessed_reliability=None
    created = create_manual_claim_endpoint(
        case_id=case_a.id,
        payload=ManualClaimCreate(
            evidence_id=ev_a.id,
            claim_text="Witness reported power outage at 09:55 UTC.",
            investigator_attribution="Det. M. Patel",
        ),
        db=db_session,
    )
    assert created.verification_status == "UNVERIFIED"
    assert created.extraction_confidence is None
    assert created.analyst_assessed_reliability is None
    assert created.confidence_score is None
    assert created.attribution_authenticated is False

    # Explicit verification endpoint transitions status to VERIFIED_BY_ANALYST and audits
    verified = verify_case_claim_endpoint(
        case_id=case_a.id,
        claim_id=created.id,
        payload=ClaimVerificationUpdate(
            verification_status="VERIFIED_BY_ANALYST",
            reviewer_attribution="Lead Analyst L. Chen",
            verification_notes="Corroborated with UPS log outage entry.",
        ),
        db=db_session,
    )
    assert verified.verification_status == "VERIFIED_BY_ANALYST"
    assert verified.attribution_authenticated is False
    hist = verified.source_location.get("verification_history", [])
    assert len(hist) == 1
    assert hist[0]["from_status"] == "UNVERIFIED"
    assert hist[0]["to_status"] == "VERIFIED_BY_ANALYST"
    assert hist[0]["reviewer_reported"] == "Lead Analyst L. Chen"
    assert hist[0]["identity_authenticated"] is False

    ver_log = (
        db_session.query(ProcessingLog)
        .filter(
            ProcessingLog.evidence_id == ev_a.id,
            ProcessingLog.processing_stage == "claim_verification",
        )
        .first()
    )
    assert ver_log is not None and ver_log.status == "success"

    # Cross-case verification attempt raises 404
    with pytest.raises(HTTPException) as exc_cross:
        verify_case_claim_endpoint(
            case_id=case_b.id,
            claim_id=created.id,
            payload=ClaimVerificationUpdate(
                verification_status="REJECTED",
                reviewer_attribution="Cross Reviewer",
            ),
            db=db_session,
        )
    assert exc_cross.value.status_code == 404

    # OpenAPI route registered on both /api and /api/v1
    paths = app.openapi()["paths"]
    assert "/api/cases/{case_id}/claims/{claim_id}/verification" in paths
    assert "/api/v1/cases/{case_id}/claims/{claim_id}/verification" in paths


# =============================================================================
# 2. DATABASE-LEVEL CASE ISOLATION & SQLITE PRAGMA FOREIGN_KEYS
# =============================================================================


def test_database_level_sql_bypass_blocked_by_constraints_and_triggers(db_session: Session):
    # 1. PRAGMA foreign_keys must be ON on active connections
    fk_status = db_session.execute(text("PRAGMA foreign_keys")).scalar()
    assert fk_status == 1

    # Also verify a brand-new standalone SQLite engine (using create_all) has PRAGMA foreign_keys=ON & composite FKs
    fresh_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=fresh_engine)
    with fresh_engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        # Check composite FKs exist on fresh evidence_claims DDL
        claim_fk_list = conn.execute(text("PRAGMA foreign_key_list(evidence_claims)")).fetchall()
        fk_tables = {row[2] for row in claim_fk_list}
        assert {"cases", "evidence", "temporal_observations", "evidence_claims"} <= fk_tables

    case_a = _new_case(db_session, "SQL-A")
    case_b = _new_case(db_session, "SQL-B")
    ev_a1 = _ingest_log(db_session, case_a.id, "sql_a1.log", "line a1")
    ev_a2 = _ingest_log(db_session, case_a.id, "sql_a2.log", "line a2")
    ev_b1 = _ingest_log(db_session, case_b.id, "sql_b1.log", "line b1")

    obs_a2 = TemporalObservation(
        case_id=case_a.id,
        evidence_id=ev_a2.id,
        timestamp_raw="2025-09-01T12:00:00Z",
        timestamp_type="LOG_ENTRY",
        source_field="LOG:iso8601",
        confidence_score=0.9,
    )
    obs_b1 = TemporalObservation(
        case_id=case_b.id,
        evidence_id=ev_b1.id,
        timestamp_raw="2025-09-01T12:05:00Z",
        timestamp_type="LOG_ENTRY",
        source_field="LOG:iso8601",
        confidence_score=0.9,
    )
    db_session.add_all([obs_a2, obs_b1])
    db_session.commit()
    db_session.refresh(obs_a2)
    db_session.refresh(obs_b1)

    now_str = datetime.now(timezone.utc).isoformat()

    # 2. Direct SQL INSERT (bypasses ORM listeners!) with cross-case evidence_id -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO evidence_claims "
                "(case_id, evidence_id, temporal_observation_id, claim_origin, modality, claim_type, "
                " claim_text, polarity, entities_json, source_field, source_location_key, source_location, "
                " extraction_method, extractor_version, confidence_score, verification_status, "
                " is_superseded, created_at, updated_at) "
                "VALUES (:cid, :eid, NULL, 'machine_extracted', 'log_record', 'log_event', "
                " 'Bypass attempt', 'affirmative', '[]', 'LOG:raw', '0', '{}', 'rule', 'v1', 0.8, 'UNVERIFIED', 0, :ts, :ts)"
            ),
            {"cid": case_a.id, "eid": ev_b1.id, "ts": now_str},
        )
    db_session.rollback()

    # 3. Direct SQL INSERT with temporal_observation_id belonging to different evidence (ev_a2) in same case -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO evidence_claims "
                "(case_id, evidence_id, temporal_observation_id, claim_origin, modality, claim_type, "
                " claim_text, polarity, entities_json, source_field, source_location_key, source_location, "
                " extraction_method, extractor_version, confidence_score, verification_status, "
                " is_superseded, created_at, updated_at) "
                "VALUES (:cid, :eid, :toid, 'machine_extracted', 'log_record', 'log_event', "
                " 'Mismatched obs', 'affirmative', '[]', 'LOG:raw', '0', '{}', 'rule', 'v1', 0.8, 'UNVERIFIED', 0, :ts, :ts)"
            ),
            {"cid": case_a.id, "eid": ev_a1.id, "toid": obs_a2.id, "ts": now_str},
        )
    db_session.rollback()

    # 4. Direct SQL INSERT with cross-case temporal_observation_id -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO evidence_claims "
                "(case_id, evidence_id, temporal_observation_id, claim_origin, modality, claim_type, "
                " claim_text, polarity, entities_json, source_field, source_location_key, source_location, "
                " extraction_method, extractor_version, confidence_score, verification_status, "
                " is_superseded, created_at, updated_at) "
                "VALUES (:cid, :eid, :toid, 'machine_extracted', 'log_record', 'log_event', "
                " 'Cross case obs', 'affirmative', '[]', 'LOG:raw', '0', '{}', 'rule', 'v1', 0.8, 'UNVERIFIED', 0, :ts, :ts)"
            ),
            {"cid": case_a.id, "eid": ev_a1.id, "toid": obs_b1.id, "ts": now_str},
        )
    db_session.rollback()

    # Create valid claims for relationship/conflict SQL tests
    c_a1 = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a1.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="SQL CA1",
        source_field="PROVENANCE:acquisition",
        extraction_method="rule_provenance_v1",
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    c_a2 = EvidenceClaim(
        case_id=case_a.id,
        evidence_id=ev_a2.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="SQL CA2",
        source_field="PROVENANCE:acquisition",
        extraction_method="rule_provenance_v1",
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    c_b1 = EvidenceClaim(
        case_id=case_b.id,
        evidence_id=ev_b1.id,
        claim_origin="machine_extracted",
        modality="provenance",
        claim_type="provenance_record",
        claim_text="SQL CB1",
        source_field="PROVENANCE:acquisition",
        extraction_method="rule_provenance_v1",
        extractor_version=CLAIM_EXTRACTOR_VERSION,
        confidence_score=1.0,
    )
    db_session.add_all([c_a1, c_a2, c_b1])
    db_session.commit()
    db_session.refresh(c_a1)
    db_session.refresh(c_a2)
    db_session.refresh(c_b1)

    # 5. Direct SQL UPDATE changing claim.case_id without changing evidence_id -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text("UPDATE evidence_claims SET case_id = :cb WHERE id = :cid"),
            {"cb": case_b.id, "cid": c_a1.id},
        )
    db_session.rollback()

    # 6. Direct SQL INSERT relationship linking cross-case claim -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO evidence_relationships "
                "(case_id, source_claim_id, target_claim_id, canonical_claim_a_id, canonical_claim_b_id, "
                " evidence_a_id, evidence_b_id, relationship_type, link_status, matching_rationale, "
                " supporting_signals, relationship_confidence, review_status, created_at) "
                "VALUES (:cid, :s, :t, :ca, :cb, :ea, :eb, 'SAME_DEVICE', 'RELATED', 'raw sql', '{}', 0.9, 'UNREVIEWED', :ts)"
            ),
            {
                "cid": case_a.id,
                "s": min(c_a1.id, c_b1.id),
                "t": max(c_a1.id, c_b1.id),
                "ca": min(c_a1.id, c_b1.id),
                "cb": max(c_a1.id, c_b1.id),
                "ea": ev_a1.id if c_a1.id < c_b1.id else ev_b1.id,
                "eb": ev_b1.id if c_a1.id < c_b1.id else ev_a1.id,
                "ts": now_str,
            },
        )
    db_session.rollback()

    # Create valid relationship in Case B, then try referencing it from ConflictAssessment in Case A
    rel_a = EvidenceRelationship(
        case_id=case_a.id,
        source_claim_id=c_a1.id,
        target_claim_id=c_a2.id,
        relationship_type="CROSS_MODAL_REFERENCE",
        link_status="RELATED",
        matching_rationale="Valid relationship A",
        relationship_confidence=0.8,
    )
    db_session.add(rel_a)
    db_session.commit()
    db_session.refresh(rel_a)

    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO conflict_assessments "
                "(case_id, relationship_id, conflict_category, is_conflict, severity, "
                " involved_evidence_ids, involved_claim_ids, detection_method, model_or_rule_version, "
                " supporting_observations, contradicting_observations, uncertainty_and_limitations, "
                " reasoning_trace, assessment_status, review_history, created_at, updated_at) "
                "VALUES (:cid, :rid, 'PROVENANCE_INCONSISTENCY', 1, 'MEDIUM', '[]', '[]', 'raw', 'v1', "
                " '[]', '[]', 'none', '{}', 'OPEN', '[]', :ts, :ts)"
            ),
            {"cid": case_b.id, "rid": rel_a.id, "ts": now_str},
        )
    db_session.rollback()

    # ORM ConflictAssessment also rejects cross-case involved_evidence_ids / involved_claim_ids
    bad_ca = ConflictAssessment(
        case_id=case_a.id,
        relationship_id=rel_a.id,
        conflict_category="PROVENANCE_INCONSISTENCY",
        is_conflict=True,
        severity="MEDIUM",
        involved_evidence_ids=[ev_a1.id, ev_b1.id],
        involved_claim_ids=[c_a1.id, c_a2.id],
        detection_method="rule",
        model_or_rule_version="v1",
        uncertainty_and_limitations="test",
    )
    db_session.add(bad_ca)
    with pytest.raises(ValueError, match="outside case"):
        db_session.flush()
    db_session.rollback()


# =============================================================================
# 3. RELATIONSHIP PAIR INTEGRITY (INSERTS, SWAPPED PAIRS & UPDATES)
# =============================================================================


def test_relationship_canonical_pair_integrity_on_inserts_and_updates(db_session: Session):
    case = _new_case(db_session, "REL-PAIR")
    ev1 = _ingest_log(db_session, case.id, "r1.log", "one")
    ev2 = _ingest_log(db_session, case.id, "r2.log", "two")
    ev3 = _ingest_log(db_session, case.id, "r3.log", "three")

    claims = []
    for ev, label in ((ev1, "C1"), (ev2, "C2"), (ev3, "C3")):
        c = EvidenceClaim(
            case_id=case.id,
            evidence_id=ev.id,
            claim_origin="machine_extracted",
            modality="provenance",
            claim_type="provenance_record",
            claim_text=label,
            source_field="PROVENANCE:acquisition",
            extraction_method="rule_provenance_v1",
            extractor_version=CLAIM_EXTRACTOR_VERSION,
            confidence_score=1.0,
        )
        db_session.add(c)
        claims.append(c)
    db_session.commit()
    for c in claims:
        db_session.refresh(c)
    c1, c2, c3 = claims
    now_str = datetime.now(timezone.utc).isoformat()

    # 1. Insert reversed (c2, c1) -> canonical columns auto-sorted to (c1, c2)
    rel = EvidenceRelationship(
        case_id=case.id,
        source_claim_id=c2.id,
        target_claim_id=c1.id,
        relationship_type="SAME_EVENT",
        link_status="RELATED",
        matching_rationale="Inserted high->low",
        relationship_confidence=0.9,
    )
    db_session.add(rel)
    db_session.commit()
    db_session.refresh(rel)
    assert rel.canonical_claim_a_id == min(c1.id, c2.id)
    assert rel.canonical_claim_b_id == max(c1.id, c2.id)
    assert rel.evidence_a_id == ev1.id
    assert rel.evidence_b_id == ev2.id

    # 2. Attempting (c1, c2) fails unordered uniqueness
    dup = EvidenceRelationship(
        case_id=case.id,
        source_claim_id=c1.id,
        target_claim_id=c2.id,
        relationship_type="SAME_EVENT",
        link_status="RELATED",
        matching_rationale="Inserted low->high duplicate",
        relationship_confidence=0.9,
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 3. Direct SQL INSERT with mismatched canonical columns (swapped a/b) -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text(
                "INSERT INTO evidence_relationships "
                "(case_id, source_claim_id, target_claim_id, canonical_claim_a_id, canonical_claim_b_id, "
                " evidence_a_id, evidence_b_id, relationship_type, link_status, matching_rationale, "
                " supporting_signals, relationship_confidence, review_status, created_at) "
                "VALUES (:cid, :s, :t, :bad_a, :bad_b, :ea, :eb, 'SAME_DEVICE', 'RELATED', 'swapped', '{}', 0.7, 'UNREVIEWED', :ts)"
            ),
            {
                "cid": case.id,
                "s": c1.id,
                "t": c3.id,
                "bad_a": c3.id,
                "bad_b": c1.id,
                "ea": ev3.id,
                "eb": ev1.id,
                "ts": now_str,
            },
        )
    db_session.rollback()

    # 4. Direct SQL UPDATE changing target_claim_id WITHOUT updating canonical_claim_b_id -> DB ABORT
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text("UPDATE evidence_relationships SET target_claim_id = :c3 WHERE id = :rid"),
            {"c3": c3.id, "rid": rel.id},
        )
    db_session.rollback()

    # 5. ORM UPDATE changing target_claim_id recomputes canonical_claim_a_id/b_id & evidence_a_id/b_id consistently
    rel_managed = db_session.query(EvidenceRelationship).filter(EvidenceRelationship.id == rel.id).first()
    rel_managed.source_claim_id = c3.id
    rel_managed.target_claim_id = c1.id
    db_session.commit()
    db_session.refresh(rel_managed)
    assert rel_managed.canonical_claim_a_id == min(c1.id, c3.id)
    assert rel_managed.canonical_claim_b_id == max(c1.id, c3.id)
    assert rel_managed.evidence_a_id == ev1.id
    assert rel_managed.evidence_b_id == ev3.id


# =============================================================================
# 4. EXTRACTOR VERSION & HISTORICAL CLAIM PRESERVATION
# =============================================================================


def test_extractor_version_upgrade_preserves_history_and_manual_claims(db_session: Session):
    case = _new_case(db_session, "VER-HIST")
    ev = _ingest_log(
        db_session,
        case.id,
        "version_test.log",
        '{"timestamp": "2025-09-01T15:00:00Z", "event": "auth_ok"}',
    )

    # Enter a manual claim first (must remain completely untouched across version upgrades)
    manual = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev.id,
        claim_text="Manual investigator note before extraction.",
        modality="manual",
        claim_type="event_assertion",
        investigator_attribution="Analyst R. Lin",
    )

    # Run extractor v1.0.0 with 3 deterministic claims
    v1_candidates = [
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Unchanged claim across versions.",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "extraction_method": "rule_structured_log_v1",
            "confidence_score": 0.90,
        },
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Old v1 phrasing for record 1.",
            "source_field": "LOG:json.record",
            "source_location_key": "1",
            "extraction_method": "rule_structured_log_v1",
            "confidence_score": 0.85,
        },
        {
            "modality": "provenance",
            "claim_type": "integrity_check",
            "claim_text": "Legacy slot removed in v1.1.",
            "source_field": "PROVENANCE:legacy_slot",
            "source_location_key": "0",
            "extraction_method": "rule_legacy_v1",
            "confidence_score": 0.80,
        },
    ]
    r1 = extract_evidence_claims(
        db=db_session,
        evidence=ev,
        extractor_version="deterministic_claim_extractor_v1.0.0",
        candidates_override=v1_candidates,
    )
    assert r1["newly_created"] == 3
    assert r1["preserved_manual"] == 1

    old_updated = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id == ev.id, EvidenceClaim.claim_text == "Old v1 phrasing for record 1.")
        .first()
    )
    old_removed = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id == ev.id, EvidenceClaim.claim_text == "Legacy slot removed in v1.1.")
        .first()
    )
    unchanged_c = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id == ev.id, EvidenceClaim.claim_text == "Unchanged claim across versions.")
        .first()
    )

    # Upgrade to v1.1.0: unchanged claim stays v1.0.0; slot 1 changes text; legacy_slot is dropped
    v2_candidates = [
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Unchanged claim across versions.",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "extraction_method": "rule_structured_log_v2",
            "confidence_score": 0.95,
        },
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Refined v1.1 claim for record 1.",
            "source_field": "LOG:json.record",
            "source_location_key": "1",
            "extraction_method": "rule_structured_log_v2",
            "confidence_score": 0.95,
        },
    ]
    r2 = extract_evidence_claims(
        db=db_session,
        evidence=ev,
        extractor_version="deterministic_claim_extractor_v1.1.0",
        candidates_override=v2_candidates,
    )
    assert r2["newly_created"] == 1
    assert r2["preserved_machine"] == 1
    assert r2["superseded_historical"] == 2
    assert r2["preserved_manual"] == 1

    db_session.refresh(unchanged_c)
    db_session.refresh(old_updated)
    db_session.refresh(old_removed)
    db_session.refresh(manual)

    new_c = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id == ev.id, EvidenceClaim.claim_text == "Refined v1.1 claim for record 1.")
        .first()
    )
    assert new_c is not None
    assert new_c.extractor_version == "deterministic_claim_extractor_v1.1.0"
    assert new_c.is_superseded is False

    # Unchanged claim preserved its original v1.0.0 provenance
    assert unchanged_c.extractor_version == "deterministic_claim_extractor_v1.0.0"
    assert unchanged_c.extraction_method == "rule_structured_log_v1"
    assert unchanged_c.is_superseded is False

    # Historical claims are NOT deleted and NOT overwritten; marked superseded cleanly
    assert old_updated.claim_text == "Old v1 phrasing for record 1."
    assert old_updated.extractor_version == "deterministic_claim_extractor_v1.0.0"
    assert old_updated.is_superseded is True
    assert old_updated.superseded_by_claim_id == new_c.id

    assert old_removed.claim_text == "Legacy slot removed in v1.1."
    assert old_removed.extractor_version == "deterministic_claim_extractor_v1.0.0"
    assert old_removed.is_superseded is True
    assert old_removed.superseded_by_claim_id is None

    # Manual claim untouched
    assert manual.claim_origin == "investigator_entered"
    assert manual.is_superseded is False
    assert manual.claim_text == "Manual investigator note before extraction."

    # List endpoint hides superseded by default, shows full history when include_superseded=True
    active_list = list_case_claims_endpoint(case_id=case.id, db=db_session)
    assert active_list.total == 3  # manual + unchanged + v1.1 refined
    full_list = list_case_claims_endpoint(case_id=case.id, include_superseded=True, db=db_session)
    assert full_list.total == 5

    # Individual historical claim remains auditable via GET
    hist_fetched = get_case_claim_endpoint(case_id=case.id, claim_id=old_updated.id, db=db_session)
    assert hist_fetched.is_superseded is True
    assert hist_fetched.superseded_by_claim_id == new_c.id
