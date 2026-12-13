"""Comprehensive tests for Milestone 2E.2.4 Audited Analyst Review API & Workflow Integration."""

from datetime import datetime, timezone
import hashlib
import sqlite3
import uuid
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.api.v1.endpoints.conflicts import (
    analyze_case_conflicts_endpoint,
    get_case_conflict_detail_endpoint,
    get_case_workflow_summary_endpoint,
    list_case_conflicts_endpoint,
    review_case_conflict_endpoint,
)
from app.core.database import SessionLocal, init_db
from app.main import app
from app.models.conflict import (
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
    install_sqlite_conflict_guards,
    migrate_legacy_conflict_assessments_sqlite,
)
from app.models.case import Case
from app.models.evidence import Evidence
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.schemas.conflict import ConflictAnalyzeRequest, ConflictReviewRequest
from app.services.conflict_detection_service import (
    ConflictDetectionConfig,
    analyze_case_conflicts,
    review_case_conflict,
)


@pytest.fixture(scope="module")
def db_session():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _setup_conflict_pair(
    db: Session,
    *,
    name: str,
    suppressed: bool = False,
    insufficient_only: bool = False,
) -> tuple[Case, ConflictAssessment]:
    case = Case(
        case_number=f"CAS-2E24-{uuid.uuid4().hex[:12]}",
        case_name=name,
        description="Milestone 2E.2.4 analyst review test case",
    )
    db.add(case)
    db.commit()
    db.refresh(case)

    ev1 = Evidence(
        case_id=case.id,
        original_filename="cam_log.txt",
        stored_filename=f"{uuid.uuid4().hex}_cam_log.txt",
        file_type="LOG",
        file_size=256,
        mime_type="text/plain",
        sha256_hash=hashlib.sha256(f"ev1:{case.id}".encode()).hexdigest(),
        source_device="Sensor-A",
        extracted_metadata={},
        processing_status="completed",
    )
    ev2 = Evidence(
        case_id=case.id,
        original_filename="badge_log.txt",
        stored_filename=f"{uuid.uuid4().hex}_badge_log.txt",
        file_type="LOG",
        file_size=256,
        mime_type="text/plain",
        sha256_hash=hashlib.sha256(f"ev2:{case.id}".encode()).hexdigest(),
        source_device="Sensor-B",
        extracted_metadata={},
        processing_status="completed",
    )
    db.add_all([ev1, ev2])
    db.flush()
    db.add_all(
        [
            Provenance(evidence_id=ev1.id, acquisition_method="export", integrity_status="verified"),
            Provenance(evidence_id=ev2.id, acquisition_method="export", integrity_status="verified"),
        ]
    )

    t1 = datetime(2026, 8, 1, 9, 0, 0, tzinfo=timezone.utc)
    obs1 = TemporalObservation(
        case_id=case.id,
        evidence_id=ev1.id,
        record_index=0,
        timestamp_raw=t1.isoformat(),
        timestamp_type="SYSTEM_LOG",
        source_field="timestamp",
        timezone_status="EXPLICIT",
        timestamp_utc=t1,
        aligned_timestamp_utc=t1,
        alignment_status="ALIGNED",
        uncertainty_seconds=1.0,
    )
    db.add(obs1)
    db.flush()

    if insufficient_only:
        c1 = EvidenceClaim(
            case_id=case.id,
            evidence_id=ev1.id,
            claim_origin="machine_extracted",
            modality="document",
            claim_type="document_attribute",
            claim_text="Unstructured single statement",
            source_field="content",
            source_location_key=f"k1_{uuid.uuid4().hex[:8]}",
            source_location={},
            extraction_method="parser",
            extractor_version="v1",
        )
        c2 = EvidenceClaim(
            case_id=case.id,
            evidence_id=ev2.id,
            claim_origin="machine_extracted",
            modality="document",
            claim_type="document_attribute",
            claim_text="Second unstructured note",
            source_field="content",
            source_location_key=f"k2_{uuid.uuid4().hex[:8]}",
            source_location={},
            extraction_method="parser",
            extractor_version="v1",
        )
    else:
        c1 = EvidenceClaim(
            case_id=case.id,
            evidence_id=ev1.id,
            temporal_observation_id=obs1.id,
            claim_origin="machine_extracted",
            modality="log",
            claim_type="log_event",
            claim_text="Vault door was open",
            subject="Vault-Door",
            predicate="state",
            object_value="open",
            polarity="affirmative",
            source_field="status",
            source_location_key=f"k1_{uuid.uuid4().hex[:8]}",
            source_location={},
            extraction_method="parser",
            extractor_version="v1",
            extraction_confidence=0.95,
        )
        c2 = EvidenceClaim(
            case_id=case.id,
            evidence_id=ev2.id,
            claim_origin="machine_extracted",
            modality="log",
            claim_type="log_event",
            claim_text="Vault door might be closed" if suppressed else "Vault door was closed",
            subject="Vault-Door",
            predicate="state",
            object_value="closed",
            polarity="uncertain" if suppressed else "affirmative",
            source_field="status",
            source_location_key=f"k2_{uuid.uuid4().hex[:8]}",
            source_location={},
            extraction_method="parser",
            extractor_version="v1",
            extraction_confidence=0.95,
        )
    db.add_all([c1, c2])
    db.flush()

    ca, cb = (c1, c2) if c1.id < c2.id else (c2, c1)
    rel = EvidenceRelationship(
        case_id=case.id,
        source_claim_id=c1.id,
        target_claim_id=c2.id,
        canonical_claim_a_id=ca.id,
        canonical_claim_b_id=cb.id,
        evidence_a_id=ca.evidence_id,
        evidence_b_id=cb.evidence_id,
        relationship_type="SAME_EVENT",
        link_status="RELATED",
        matching_rationale="Test fixture",
        supporting_signals={},
        relationship_confidence=1.0,
        review_status="CONFIRMED",
    )
    db.add(rel)
    db.commit()

    res = analyze_case_conflicts(db, case.id, relationship_ids=[rel.id])
    target_state = (
        "SUPPRESSED"
        if suppressed
        else ("INSUFFICIENT_INFORMATION" if insufficient_only else "DETECTED")
    )
    chosen = next(a for a in res["assessments"] if a.decision_state == target_state)
    return case, chosen


def test_01_accept_detected_finding(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="Accept Test")
    res = review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="ACCEPTED",
            reviewer_attribution="Analyst Alice (Local Demo)",
            reviewer_notes="Verified state contradiction against primary door log.",
        ),
        db=db_session,
    )
    assert res.previous_assessment_status == "OPEN"
    assert res.new_assessment_status == "ACCEPTED"
    assert res.assessment.assessment_status == "ACCEPTED"
    assert res.assessment.reviewer_decision == "ACCEPTED"
    assert res.assessment.human_review_required is False
    assert res.attribution_authenticated is False
    assert len(res.assessment.review_history) == 1
    assert res.assessment.review_history[0]["reviewer_attribution"] == "Analyst Alice (Local Demo)"


def test_02_and_11_reject_finding_and_preserve_historically(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="Reject Test")
    res = review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="REJECTED",
            reviewer_attribution="Analyst Bob",
            reviewer_notes="Sensor-B reported stale cached status prior to maintenance window.",
        ),
        db=db_session,
    )
    assert res.new_assessment_status == "REJECTED"
    listed = list_case_conflicts_endpoint(
        case_id=case.id,
        assessment_status="REJECTED",
        include_historical=True,
        db=db_session,
    )
    assert listed.total == 1
    assert listed.items[0].id == assessment.id
    assert listed.items[0].reviewer_notes == "Sensor-B reported stale cached status prior to maintenance window."


def test_03_defer_finding(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="Defer Test")
    res = review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="DEFERRED",
            reviewer_attribution="Analyst Carol",
            reviewer_notes="Awaiting physical badge reader calibration sheet.",
        ),
        db=db_session,
    )
    assert res.new_assessment_status == "DEFERRED"
    assert res.assessment.human_review_required is True


def test_04_mark_finding_inconclusive(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="Inconclusive Test")
    res = review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="INCONCLUSIVE",
            reviewer_attribution="Analyst Dan",
            reviewer_notes="Evidence neither confirms nor refutes physical relay bounce.",
        ),
        db=db_session,
    )
    assert res.new_assessment_status == "INCONCLUSIVE"
    assert res.assessment.human_review_required is True


def test_05_and_13_preserve_previous_history_across_repeated_reviews(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="History Chain")
    review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="DEFERRED",
            reviewer_attribution="Analyst E",
            reviewer_notes="Initial deferral",
        ),
        db=db_session,
    )
    review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="INCONCLUSIVE",
            reviewer_attribution="Analyst F",
            reviewer_notes="Second look inconclusive",
        ),
        db=db_session,
    )
    final = review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="ACCEPTED",
            reviewer_attribution="Lead Analyst",
            reviewer_notes="Third review confirmed conflict after log audit",
        ),
        db=db_session,
    )
    hist = final.assessment.review_history
    assert len(hist) == 3
    assert [(h["previous_assessment_status"], h["new_assessment_status"]) for h in hist] == [
        ("OPEN", "DEFERRED"),
        ("DEFERRED", "INCONCLUSIVE"),
        ("INCONCLUSIVE", "ACCEPTED"),
    ]
    assert [h["reviewer_notes"] for h in hist] == [
        "Initial deferral",
        "Second look inconclusive",
        "Third review confirmed conflict after log audit",
    ]


def test_06_and_10_reanalysis_preserves_all_analyst_decisions_and_notes(db_session: Session):
    for status_choice in ("ACCEPTED", "REJECTED", "DEFERRED", "INCONCLUSIVE"):
        case, assessment = _setup_conflict_pair(db_session, name=f"Preserve {status_choice}")
        note = f"Preserved analyst note for {status_choice}"
        review_case_conflict_endpoint(
            case_id=case.id,
            conflict_id=assessment.id,
            payload=ConflictReviewRequest(
                review_decision=status_choice,  # type: ignore[arg-type]
                reviewer_attribution="Reviewer X",
                reviewer_notes=note,
            ),
            db=db_session,
        )

        # Re-analyze with same version and upgraded version
        analyze_case_conflicts(
            db_session,
            case.id,
            relationship_ids=[assessment.relationship_id],
        )
        r_up = analyze_case_conflicts(
            db_session,
            case.id,
            relationship_ids=[assessment.relationship_id],
            config=ConflictDetectionConfig(detector_version="conflict_detector_v2.0.0"),
        )
        assert r_up["preserved_analyst_decisions"] == 1
        db_session.refresh(assessment)
        assert assessment.assessment_status == status_choice
        assert assessment.reviewer_decision == status_choice
        assert assessment.reviewer_notes == note
        assert len(assessment.review_history) == 1


def test_07_reject_invalid_transitions(db_session: Session):
    # 7a. Unknown review decision blocked by Pydantic
    with pytest.raises(ValidationError):
        ConflictReviewRequest(
            review_decision="OPEN",  # type: ignore[arg-type]
            reviewer_attribution="Analyst",
            reviewer_notes="Invalid revert to OPEN",
        )

    # 7b. Accepting a SUPPRESSED or INSUFFICIENT_INFORMATION finding must fail
    case_sup, sup_assessment = _setup_conflict_pair(db_session, name="Suppressed No Accept", suppressed=True)
    assert sup_assessment.decision_state == "SUPPRESSED"
    with pytest.raises(HTTPException) as exc_sup:
        review_case_conflict_endpoint(
            case_id=case_sup.id,
            conflict_id=sup_assessment.id,
            payload=ConflictReviewRequest(
                review_decision="ACCEPTED",
                reviewer_attribution="Analyst",
                reviewer_notes="Should not allow accepting suppressed finding",
            ),
            db=db_session,
        )
    assert exc_sup.value.status_code == 400

    case_ins, ins_assessment = _setup_conflict_pair(db_session, name="Insufficient No Accept", insufficient_only=True)
    assert ins_assessment.decision_state == "INSUFFICIENT_INFORMATION"
    with pytest.raises(ValueError):
        review_case_conflict(
            db_session,
            case_ins.id,
            ins_assessment.id,
            review_decision="ACCEPTED",
            reviewer_attribution="Analyst",
            reviewer_notes="Should fail",
        )

    # 7c. Reviewing superseded historical assessment rejected
    case_ver, old_assessment = _setup_conflict_pair(db_session, name="Superseded History Guard")
    analyze_case_conflicts(
        db_session,
        case_ver.id,
        relationship_ids=[old_assessment.relationship_id],
        config=ConflictDetectionConfig(detector_version="conflict_detector_v2.1.0"),
    )
    db_session.refresh(old_assessment)
    assert old_assessment.is_current is False
    with pytest.raises(ValueError, match="superseded historical"):
        review_case_conflict(
            db_session,
            case_ver.id,
            old_assessment.id,
            review_decision="ACCEPTED",
            reviewer_attribution="Analyst",
            reviewer_notes="Should reject historical version review",
        )


def test_08_reject_cross_case_review(db_session: Session):
    case_a, assessment_a = _setup_conflict_pair(db_session, name="Case A Owner")
    case_b, _ = _setup_conflict_pair(db_session, name="Case B Attacker")

    with pytest.raises(HTTPException) as exc_404:
        review_case_conflict_endpoint(
            case_id=case_b.id,
            conflict_id=assessment_a.id,
            payload=ConflictReviewRequest(
                review_decision="REJECTED",
                reviewer_attribution="Cross-case Attempt",
                reviewer_notes="Unauthorized cross-case review",
            ),
            db=db_session,
        )
    assert exc_404.value.status_code == 404
    db_session.refresh(assessment_a)
    assert assessment_a.assessment_status == "OPEN"
    assert assessment_a.review_history == []


def test_09_reject_missing_required_review_information(db_session: Session):
    case, assessment = _setup_conflict_pair(db_session, name="Blank Validation")
    with pytest.raises(ValidationError):
        ConflictReviewRequest(
            review_decision="ACCEPTED",
            reviewer_attribution="   ",
            reviewer_notes="Valid note",
        )
    with pytest.raises(ValidationError):
        ConflictReviewRequest(
            review_decision="ACCEPTED",
            reviewer_attribution="Valid Analyst",
            reviewer_notes="   ",
        )
    with pytest.raises(ValueError):
        review_case_conflict(
            db_session,
            case.id,
            assessment.id,
            review_decision="ACCEPTED",
            reviewer_attribution="A",
            reviewer_notes="Too short attr",
        )


def test_12_database_transaction_rollback_on_commit_error(db_session: Session, monkeypatch):
    case, assessment = _setup_conflict_pair(db_session, name="Rollback Safety")
    orig_commit = db_session.commit

    def _boom():
        raise RuntimeError("Simulated commit failure")

    monkeypatch.setattr(db_session, "commit", _boom)
    with pytest.raises(RuntimeError, match="Simulated commit failure"):
        review_case_conflict(
            db_session,
            case.id,
            assessment.id,
            review_decision="ACCEPTED",
            reviewer_attribution="Analyst Rollback",
            reviewer_notes="Must not persist on error",
        )
    monkeypatch.setattr(db_session, "commit", orig_commit)

    db_session.refresh(assessment)
    assert assessment.assessment_status == "OPEN"
    assert assessment.reviewer_decision is None
    assert assessment.review_history == []


def test_14_api_consistency_overview_enriched_detail_and_workflow_summary(db_session: Session):
    paths = app.openapi()["paths"]
    for route in (
        "/api/cases/{case_id}/conflicts/{conflict_id}/review",
        "/api/v1/cases/{case_id}/conflicts/{conflict_id}/review",
        "/api/cases/{case_id}/workflow-summary",
        "/api/v1/cases/{case_id}/workflow-summary",
    ):
        assert route in paths, f"Missing OpenAPI route: {route}"

    case, assessment = _setup_conflict_pair(db_session, name="API Enriched Detail")
    review_case_conflict_endpoint(
        case_id=case.id,
        conflict_id=assessment.id,
        payload=ConflictReviewRequest(
            review_decision="ACCEPTED",
            reviewer_attribution="Analyst G",
            reviewer_notes="API summary consistency verification",
        ),
        db=db_session,
    )

    listed = list_case_conflicts_endpoint(case_id=case.id, db=db_session)
    assert listed.summary is not None
    assert listed.summary.total_current == 2
    assert listed.summary.detected_count == 1
    assert listed.summary.suppressed_count == 1
    assert listed.summary.accepted_count == 1
    assert listed.summary.open_count == 0

    detail = get_case_conflict_detail_endpoint(case_id=case.id, conflict_id=assessment.id, db=db_session)
    assert len(detail.involved_claims) == 2
    assert len(detail.involved_evidence) == 2
    assert detail.involved_evidence[0]["provenance"]["integrity_status"] == "verified"
    assert len(detail.temporal_observations) == 1

    wf = get_case_workflow_summary_endpoint(case_id=case.id, db=db_session)
    assert wf.case_id == case.id
    assert wf.evidence_count == 2
    assert wf.claims_count == 2
    assert wf.verified_relationships_count == 1
    assert wf.conflicts_detected_count == 1
    assert wf.conflicts_reviewed_count == 1


def test_15_legacy_database_migration_and_review_compatibility(tmp_path):
    legacy_db = tmp_path / "legacy_pre_2e24.db"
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
            updated_at DATETIME NOT NULL
        );
        INSERT INTO cases(id, case_number, case_name) VALUES (1, 'CAS-MIG-1', 'Migrated Case');
        INSERT INTO evidence_relationships(id, case_id) VALUES (10, 1);
        INSERT INTO conflict_assessments (
            id, case_id, relationship_id, conflict_category, is_conflict, severity,
            involved_evidence_ids, involved_claim_ids, detection_method, model_or_rule_version,
            supporting_observations, contradicting_observations, uncertainty_and_limitations,
            reasoning_trace, assessment_status, reviewer_decision, reviewer_notes, review_history,
            created_at, updated_at
        ) VALUES (
            3, 1, 10, 'SEMANTIC_CONTRADICTION', 1, 'HIGH',
            '[1,2]', '[1,2]', 'legacy_det', 'v0.9',
            '[]', '[]', 'Historical conflict waiting review', '{"rule":"legacy"}',
            'OPEN', NULL, NULL, '[]',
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
            assert conn.execute(text("PRAGMA integrity_check")).scalar() == "ok"
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            row = conn.execute(
                text("SELECT decision_state, is_current, assessment_status FROM conflict_assessments WHERE id = 3")
            ).mappings().first()
            assert row is not None
            assert row["decision_state"] == "DETECTED"
            assert row["is_current"] == 1
            assert row["assessment_status"] == "OPEN"
    finally:
        eng.dispose()
