"""Regression tests for Milestone 2E.1.2 — Separated Confidence Semantics & Extractor Provenance."""

import io
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import pytest
from fastapi import UploadFile
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.endpoints.cases import create_case
from app.api.v1.endpoints.claims import (
    create_manual_claim_endpoint,
    extract_case_claims_endpoint,
    get_case_claim_endpoint,
    list_case_claims_endpoint,
    verify_case_claim_endpoint,
)
from app.core.database import Base, SessionLocal, init_db
from app.models.case import Case
from app.models.conflict import (
    ClaimExtractionObservation,
    EvidenceClaim,
    install_sqlite_conflict_guards,
    migrate_legacy_evidence_claims_sqlite,
)
from app.models.evidence import Evidence
from app.schemas.case import CaseCreate
from app.schemas.conflict import ClaimVerificationUpdate, ManualClaimCreate
from app.services.claim_extractor import (
    create_manual_claim,
    extract_evidence_claims,
    verify_claim,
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
            case_name=f"2E1.2 {suffix}",
            case_number=f"CAS-2E12-{suffix}-{ts}",
            description="Milestone 2E.1.2 regression tests.",
        ),
        db=db,
    )


def _ingest_log(db: Session, case_id: int, name: str, body: str) -> Evidence:
    return ingest_evidence_file(
        db=db,
        case_id=case_id,
        upload_file=UploadFile(
            file=io.BytesIO(body.encode("utf-8")),
            filename=name,
            headers={"content-type": "text/plain"},
        ),
        acquisition_method="audit_2e12",
        source_device=f"src-{name}",
    )


# =============================================================================
# 1. SEPARATED CONFIDENCE DIMENSIONS & BOUNDS
# =============================================================================


def test_separated_confidence_dimensions_never_conflated(db_session: Session):
    case = _new_case(db_session, "CONF")
    ev = _ingest_log(db_session, case.id, "conf.log", '{"timestamp": "2025-10-01T10:00:00Z", "event": "open"}')

    # Machine extraction sets extraction_confidence only; leaves analyst_assessed_reliability and confidence_score None
    ext_res = extract_case_claims_endpoint(case_id=case.id, payload=None, db=db_session)
    assert ext_res.newly_extracted_claims > 0

    listed = list_case_claims_endpoint(case_id=case.id, db=db_session)
    machine_claims = [c for c in listed.items if c.claim_origin == "machine_extracted"]
    assert len(machine_claims) >= 2
    for mc in machine_claims:
        assert mc.extraction_confidence is not None
        assert 0.0 <= mc.extraction_confidence <= 1.0
        assert mc.analyst_assessed_reliability is None
        assert mc.confidence_score is None
        assert mc.verification_status == "UNVERIFIED"
        assert len(mc.extraction_observations) == 1
        assert mc.extraction_observations[0].extractor_version == ext_res.extractor_version

    # Manual claim without reliability score -> both extraction_confidence & analyst_assessed_reliability are None
    m_unscored = create_manual_claim_endpoint(
        case_id=case.id,
        payload=ManualClaimCreate(
            evidence_id=ev.id,
            claim_text="USB drive recovered from desk drawer.",
            investigator_attribution="Det. Ortiz",
        ),
        db=db_session,
    )
    assert m_unscored.extraction_confidence is None
    assert m_unscored.analyst_assessed_reliability is None
    assert m_unscored.confidence_score is None
    assert m_unscored.verification_status == "UNVERIFIED"
    assert m_unscored.attribution_authenticated is False

    # High analyst_assessed_reliability does NOT imply VERIFIED_BY_ANALYST
    m_scored = create_manual_claim_endpoint(
        case_id=case.id,
        payload=ManualClaimCreate(
            evidence_id=ev.id,
            claim_text="Server rack seal intact at seizure.",
            investigator_attribution="Det. Ortiz",
            analyst_assessed_reliability=0.92,
        ),
        db=db_session,
    )
    assert m_scored.extraction_confidence is None
    assert m_scored.analyst_assessed_reliability == pytest.approx(0.92)
    assert m_scored.confidence_score is None
    assert m_scored.verification_status == "UNVERIFIED"

    # Legacy field 'confidence_score' rejected on ManualClaimCreate (extra="forbid")
    with pytest.raises(ValidationError):
        ManualClaimCreate(
            evidence_id=ev.id,
            claim_text="Legacy field blocked",
            investigator_attribution="Det. Ortiz",
            confidence_score=0.9,
        )

    # Updating analyst_assessed_reliability via verify endpoint leaves extraction_confidence untouched on machine claim
    mc0 = machine_claims[0]
    orig_ext_conf = mc0.extraction_confidence
    verified_mc = verify_case_claim_endpoint(
        case_id=case.id,
        claim_id=mc0.id,
        payload=ClaimVerificationUpdate(
            verification_status="VERIFIED_BY_ANALYST",
            reviewer_attribution="Analyst T. Moore",
            analyst_assessed_reliability=0.80,
            verification_notes="Confirmed against custody manifest.",
        ),
        db=db_session,
    )
    assert verified_mc.extraction_confidence == pytest.approx(orig_ext_conf)
    assert verified_mc.analyst_assessed_reliability == pytest.approx(0.80)
    assert verified_mc.verification_status == "VERIFIED_BY_ANALYST"

    # Out-of-bounds validation on ORM & schema
    with pytest.raises(ValueError, match="extraction_confidence"):
        EvidenceClaim(extraction_confidence=1.2)
    with pytest.raises(ValueError, match="analyst_assessed_reliability"):
        EvidenceClaim(analyst_assessed_reliability=-0.05)


# =============================================================================
# 2. LEGACY SQLITE NON-DESTRUCTIVE MIGRATION
# =============================================================================


def test_legacy_sqlite_non_destructive_migration():
    """Verify legacy pre-2E.1.2 SQLite DB migrates cleanly without reinterpreting ambiguous historical scores."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "legacy_forensics.db"
        raw = sqlite3.connect(str(db_path))
        try:
            raw.executescript(
                """
                PRAGMA foreign_keys=ON;
                CREATE TABLE cases (id INTEGER PRIMARY KEY, case_number TEXT UNIQUE, case_name TEXT, status TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE evidence (id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE, original_filename TEXT, stored_filename TEXT UNIQUE, file_type TEXT, file_size INTEGER, mime_type TEXT, sha256_hash TEXT, processing_status TEXT, uploaded_at TEXT);
                CREATE TABLE temporal_observations (id INTEGER PRIMARY KEY, evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE, case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE, record_index INTEGER DEFAULT 0, timestamp_raw TEXT, timestamp_type TEXT, source_field TEXT, timezone_status TEXT, timestamp_precision TEXT, alignment_status TEXT, extraction_method TEXT, confidence_score FLOAT, reliability_metadata JSON, alignment_history JSON, created_at TEXT, updated_at TEXT);
                CREATE TABLE evidence_claims (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
                    evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
                    temporal_observation_id INTEGER REFERENCES temporal_observations(id) ON DELETE SET NULL,
                    claim_origin VARCHAR(32) NOT NULL,
                    modality VARCHAR(50) NOT NULL,
                    claim_type VARCHAR(64) NOT NULL,
                    claim_text TEXT NOT NULL,
                    subject VARCHAR(255),
                    predicate VARCHAR(128),
                    object_value TEXT,
                    polarity VARCHAR(32) NOT NULL,
                    event_reference VARCHAR(255),
                    entities_json JSON NOT NULL,
                    temporal_start_utc DATETIME,
                    temporal_end_utc DATETIME,
                    temporal_uncertainty_seconds FLOAT,
                    source_field VARCHAR(128) NOT NULL,
                    source_location_key VARCHAR(128) NOT NULL,
                    source_location JSON NOT NULL,
                    extraction_method VARCHAR(128) NOT NULL,
                    extractor_version VARCHAR(64) NOT NULL,
                    confidence_score FLOAT NOT NULL CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
                    verification_status VARCHAR(32) NOT NULL,
                    investigator_attribution VARCHAR(255),
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                );
                INSERT INTO cases VALUES (1, 'CAS-LEG-1', 'Legacy Case', 'active', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
                INSERT INTO evidence VALUES (10, 1, 'legacy.log', 'stored_leg.log', 'LOG', 100, 'text/plain', 'abc', 'completed', '2025-01-01T00:00:00Z');
                INSERT INTO evidence_claims VALUES (101, 1, 10, NULL, 'machine_extracted', 'provenance', 'provenance_record', 'Legacy machine claim', NULL, NULL, NULL, 'affirmative', NULL, '[]', NULL, NULL, NULL, 'PROVENANCE:acquisition', '0', '{}', 'rule_provenance_v1', 'deterministic_claim_extractor_v1.0.0', 0.88, 'UNVERIFIED', NULL, '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
                INSERT INTO evidence_claims VALUES (102, 1, 10, NULL, 'investigator_entered', 'manual', 'event_assertion', 'Legacy manual claim', NULL, NULL, NULL, 'affirmative', NULL, '[]', NULL, NULL, NULL, 'MANUAL:note', 'manual:Det', '{}', 'manual_investigator_entry', 'manual_v1', 1.0, 'VERIFIED_BY_ANALYST', 'Det. Legacy', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
                INSERT INTO evidence_claims VALUES (103, 1, 10, NULL, 'machine_extracted', 'log_record', 'log_event', 'Legacy default-score machine claim', NULL, NULL, NULL, 'affirmative', NULL, '[]', NULL, NULL, NULL, 'LOG:raw', '0', '{}', 'rule_structured_log_v1', 'deterministic_claim_extractor_v1.0.0', 1.0, 'UNVERIFIED', NULL, '2025-01-02T00:00:00Z', '2025-01-02T00:00:00Z');
                """
            )
            raw.commit()
        finally:
            raw.close()

        tmp_engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        try:
            # Repeat startup steps 3 times to confirm idempotency
            for _ in range(3):
                migrate_legacy_evidence_claims_sqlite(tmp_engine)
                Base.metadata.create_all(bind=tmp_engine)
                with tmp_engine.begin() as conn:
                    install_sqlite_conflict_guards(conn)

            with tmp_engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT id, claim_origin, extraction_confidence, analyst_assessed_reliability, "
                        "confidence_score, created_at, updated_at "
                        "FROM evidence_claims ORDER BY id ASC"
                    )
                ).fetchall()
                assert len(rows) == 3
                # Legacy ambiguous confidence_score values are preserved untouched and NOT backfilled
                # into extraction_confidence or analyst_assessed_reliability.
                assert rows[0] == (
                    101, "machine_extracted", None, None, pytest.approx(0.88),
                    "2025-01-01T00:00:00Z", "2025-01-01T00:00:00Z",
                )
                assert rows[1] == (
                    102, "investigator_entered", None, None, pytest.approx(1.0),
                    "2025-01-01T00:00:00Z", "2025-01-01T00:00:00Z",
                )
                assert rows[2] == (
                    103, "machine_extracted", None, None, pytest.approx(1.0),
                    "2025-01-02T00:00:00Z", "2025-01-02T00:00:00Z",
                )

                col_notnull = {
                    r[1]: r[3] for r in conn.execute(text("PRAGMA table_info(evidence_claims)")).fetchall()
                }
                assert col_notnull["confidence_score"] == 0
                assert col_notnull["extraction_confidence"] == 0
                assert col_notnull["analyst_assessed_reliability"] == 0
                assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
                assert conn.execute(text("PRAGMA integrity_check")).fetchall() == [("ok",)]
        finally:
            tmp_engine.dispose()


# =============================================================================
# 3. EXTRACTOR-VERSION REPRODUCTION OBSERVATIONS
# =============================================================================


def test_extractor_version_reproduction_observations_and_supersession(db_session: Session):
    case = _new_case(db_session, "OBS")
    ev = _ingest_log(db_session, case.id, "obs.log", '{"timestamp": "2025-10-02T12:00:00Z", "event": "sync"}')

    manual = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev.id,
        claim_text="Manual note stays untouched across extractor versions.",
        modality="manual",
        claim_type="event_assertion",
        investigator_attribution="Analyst W. Bell",
        analyst_assessed_reliability=0.75,
    )

    # 1. v1.0.0 creates claims (1 stable, 1 that will change in v1.1.0, 1 legacy that will disappear)
    v1_cands = [
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Stable event log sync at 12:00:00Z.",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "source_location": {"record_index": 0, "rule": "v1"},
            "extraction_method": "rule_structured_log_v1",
            "extraction_confidence": 0.90,
        },
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Legacy wording for record 1.",
            "source_field": "LOG:json.record",
            "source_location_key": "1",
            "source_location": {"record_index": 1},
            "extraction_method": "rule_structured_log_v1",
            "extraction_confidence": 0.85,
        },
        {
            "modality": "provenance",
            "claim_type": "integrity_check",
            "claim_text": "Obsolete slot dropped in v1.1.0.",
            "source_field": "PROVENANCE:legacy_slot",
            "source_location_key": "0",
            "source_location": {},
            "extraction_method": "rule_legacy_v1",
            "extraction_confidence": 0.80,
        },
    ]
    res_v1 = extract_evidence_claims(
        db=db_session,
        evidence=ev,
        extractor_version="v1.0.0",
        candidates_override=v1_cands,
    )
    assert res_v1["newly_created"] == 3
    assert res_v1["recorded_reproductions"] == 0

    stable_claim = (
        db_session.query(EvidenceClaim)
        .filter(EvidenceClaim.evidence_id == ev.id, EvidenceClaim.claim_text == "Stable event log sync at 12:00:00Z.")
        .first()
    )
    assert stable_claim is not None
    orig_method = stable_claim.extraction_method
    orig_version = stable_claim.extractor_version
    orig_created_at = stable_claim.created_at
    orig_ext_conf = stable_claim.extraction_confidence

    # 2. v1.1.0 reproduces the identical claim text cleanly with rule_structured_log_v2 & extraction_confidence=0.97
    v2_cands = [
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Stable event log sync at 12:00:00Z.",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "source_location": {"record_index": 0, "rule": "v2"},
            "extraction_method": "rule_structured_log_v2",
            "extraction_confidence": 0.97,
        },
        {
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Refined v1.1.0 wording for record 1.",
            "source_field": "LOG:json.record",
            "source_location_key": "1",
            "source_location": {"record_index": 1},
            "extraction_method": "rule_structured_log_v2",
            "extraction_confidence": 0.96,
        },
    ]
    res_v2 = extract_evidence_claims(
        db=db_session,
        evidence=ev,
        extractor_version="v1.1.0",
        candidates_override=v2_cands,
    )
    assert res_v2["newly_created"] == 1
    assert res_v2["preserved_machine"] == 1
    assert res_v2["recorded_reproductions"] == 1
    assert res_v2["superseded_historical"] == 2
    assert res_v2["preserved_manual"] == 1

    db_session.refresh(stable_claim)
    # Original claim provenance remains untouched (v1.1.0 does NOT masquerade as original generator)
    assert stable_claim.extraction_method == orig_method == "rule_structured_log_v1"
    assert stable_claim.extractor_version == orig_version == "v1.0.0"
    assert stable_claim.created_at == orig_created_at
    assert stable_claim.extraction_confidence == pytest.approx(orig_ext_conf)

    # Observations contain BOTH v1.0.0 and v1.1.0 in chronological order
    obs_rows = (
        db_session.query(ClaimExtractionObservation)
        .filter(ClaimExtractionObservation.claim_id == stable_claim.id)
        .order_by(ClaimExtractionObservation.id.asc())
        .all()
    )
    assert len(obs_rows) == 2
    assert obs_rows[0].extractor_version == "v1.0.0"
    assert obs_rows[0].extraction_method == "rule_structured_log_v1"
    assert obs_rows[1].extractor_version == "v1.1.0"
    assert obs_rows[1].extraction_method == "rule_structured_log_v2"
    assert obs_rows[1].extraction_confidence == pytest.approx(0.97)
    assert obs_rows[1].observed_at >= obs_rows[0].observed_at

    # 3. Repeated v1.1.0 execution MUST be idempotent and MUST NOT duplicate the observation
    res_v2_repeat = extract_evidence_claims(
        db=db_session,
        evidence=ev,
        extractor_version="v1.1.0",
        candidates_override=v2_cands,
    )
    assert res_v2_repeat["newly_created"] == 0
    assert res_v2_repeat["recorded_reproductions"] == 0
    assert (
        db_session.query(ClaimExtractionObservation)
        .filter(ClaimExtractionObservation.claim_id == stable_claim.id)
        .count()
        == 2
    )

    # 4. API serialization surfaces extraction_observations on GET
    fetched = get_case_claim_endpoint(case_id=case.id, claim_id=stable_claim.id, db=db_session)
    assert [o.extractor_version for o in fetched.extraction_observations] == ["v1.0.0", "v1.1.0"]

    # Manual claim has 0 extraction observations and stays untouched
    fetched_manual = get_case_claim_endpoint(case_id=case.id, claim_id=manual.id, db=db_session)
    assert fetched_manual.extraction_observations == []
    assert fetched_manual.is_superseded is False
    assert fetched_manual.analyst_assessed_reliability == pytest.approx(0.75)


# =============================================================================
# 4. VERIFICATION HISTORY NESTED JSON PERSISTENCE ACROSS FRESH SESSIONS
# =============================================================================


def test_verification_history_persists_across_fresh_sessions(db_session: Session):
    case = _new_case(db_session, "HIST-JSON")
    ev = _ingest_log(db_session, case.id, "hist.log", '{"timestamp": "2025-10-03T08:00:00Z", "event": "check"}')
    manual = create_manual_claim(
        db=db_session,
        case_id=case.id,
        evidence_id=ev.id,
        claim_text="Disk tray was unlabeled prior to intake.",
        modality="manual",
        claim_type="provenance_record",
        investigator_attribution="Tech A. Rao",
    )
    claim_id = manual.id

    # Execute 3 sequential transitions on brand-new independent SessionLocal instances
    transitions = [
        ("DISPUTED", "Reviewer 1", "Initial intake photo unclear.", 0.40),
        ("VERIFIED_BY_ANALYST", "Reviewer 2", "Verified against tray barcode photo.", 0.88),
        ("REJECTED", "Reviewer 3", "Superseded by physical evidence re-inspection.", 0.15),
    ]
    for status_val, reviewer, note, rel in transitions:
        s = SessionLocal()
        try:
            verify_claim(
                db=s,
                case_id=case.id,
                claim_id=claim_id,
                verification_status=status_val,
                reviewer_attribution=reviewer,
                verification_notes=note,
                analyst_assessed_reliability=rel,
            )
        finally:
            s.close()

    # Read back from a completely fresh session
    s_verify = SessionLocal()
    try:
        fetched = get_case_claim_endpoint(case_id=case.id, claim_id=claim_id, db=s_verify)
        assert fetched.verification_status == "REJECTED"
        assert fetched.analyst_assessed_reliability == pytest.approx(0.15)
        assert fetched.extraction_confidence is None
        assert fetched.attribution_authenticated is False

        hist = fetched.source_location.get("verification_history", [])
        assert len(hist) == 3
        assert [h["to_status"] for h in hist] == ["DISPUTED", "VERIFIED_BY_ANALYST", "REJECTED"]
        assert [h["from_status"] for h in hist] == ["UNVERIFIED", "DISPUTED", "VERIFIED_BY_ANALYST"]
        assert [h["reviewer_reported"] for h in hist] == ["Reviewer 1", "Reviewer 2", "Reviewer 3"]
        assert all(h["identity_authenticated"] is False for h in hist)
        assert all(h["attribution_kind"] == "self_reported_text" for h in hist)
    finally:
        s_verify.close()


# =============================================================================
# 5. SUPERSESSION INTEGRITY (SAME CASE + SAME EVIDENCE) & STARTUP MODES
# =============================================================================


def test_supersession_same_case_and_same_evidence_integrity(db_session: Session):
    case_a = _new_case(db_session, "SUP-A")
    case_b = _new_case(db_session, "SUP-B")
    ev_a1 = _ingest_log(db_session, case_a.id, "sup_a1.log", "line 1")
    ev_a2 = _ingest_log(db_session, case_a.id, "sup_a2.log", "line 2")
    ev_b1 = _ingest_log(db_session, case_b.id, "sup_b1.log", "line 3")

    # 3-step historical supersession chain on ev_a1 (v1 -> v2 -> v3)
    extract_evidence_claims(
        db=db_session,
        evidence=ev_a1,
        extractor_version="v1.0.0",
        candidates_override=[{
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Chain phrasing v1",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "extraction_method": "rule_v1",
            "extraction_confidence": 0.80,
        }],
    )
    extract_evidence_claims(
        db=db_session,
        evidence=ev_a1,
        extractor_version="v2.0.0",
        candidates_override=[{
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Chain phrasing v2",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "extraction_method": "rule_v2",
            "extraction_confidence": 0.85,
        }],
    )
    extract_evidence_claims(
        db=db_session,
        evidence=ev_a1,
        extractor_version="v3.0.0",
        candidates_override=[{
            "modality": "log_record",
            "claim_type": "log_event",
            "claim_text": "Chain phrasing v3",
            "source_field": "LOG:json.record",
            "source_location_key": "0",
            "extraction_method": "rule_v3",
            "extraction_confidence": 0.90,
        }],
    )

    c_v1 = db_session.query(EvidenceClaim).filter(EvidenceClaim.evidence_id == ev_a1.id, EvidenceClaim.claim_text == "Chain phrasing v1").first()
    c_v2 = db_session.query(EvidenceClaim).filter(EvidenceClaim.evidence_id == ev_a1.id, EvidenceClaim.claim_text == "Chain phrasing v2").first()
    c_v3 = db_session.query(EvidenceClaim).filter(EvidenceClaim.evidence_id == ev_a1.id, EvidenceClaim.claim_text == "Chain phrasing v3").first()
    assert c_v1.is_superseded is True and c_v1.superseded_by_claim_id == c_v2.id
    assert c_v2.is_superseded is True and c_v2.superseded_by_claim_id == c_v3.id
    assert c_v3.is_superseded is False and c_v3.superseded_by_claim_id is None

    # Historical chain remains retrievable via include_superseded=True & direct GET
    full = list_case_claims_endpoint(case_id=case_a.id, evidence_id=ev_a1.id, include_superseded=True, db=db_session)
    assert [item.id for item in full.items] == [c_v1.id, c_v2.id, c_v3.id]
    assert get_case_claim_endpoint(case_id=case_a.id, claim_id=c_v1.id, db=db_session).superseded_by_claim_id == c_v2.id

    # Create target claims on ev_a2 (same case, DIFFERENT evidence) and ev_b1 (DIFFERENT case)
    c_a2 = EvidenceClaim(
        case_id=case_a.id, evidence_id=ev_a2.id, claim_origin="machine_extracted",
        modality="log_record", claim_type="log_event", claim_text="Other evidence same case",
        source_field="LOG:json.record", extraction_method="rule_v1", extractor_version="v1.0.0",
        extraction_confidence=0.9,
    )
    c_b1 = EvidenceClaim(
        case_id=case_b.id, evidence_id=ev_b1.id, claim_origin="machine_extracted",
        modality="log_record", claim_type="log_event", claim_text="Other case",
        source_field="LOG:json.record", extraction_method="rule_v1", extractor_version="v1.0.0",
        extraction_confidence=0.9,
    )
    db_session.add_all([c_a2, c_b1])
    db_session.commit()
    db_session.refresh(c_a2)
    db_session.refresh(c_b1)

    # Cross-case supersession rejected by ORM and direct SQL
    c_v3.superseded_by_claim_id = c_b1.id
    with pytest.raises(ValueError, match="superseded_by_claim_id"):
        db_session.flush()
    db_session.rollback()

    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text("UPDATE evidence_claims SET superseded_by_claim_id = :bad WHERE id = :cid"),
            {"bad": c_b1.id, "cid": c_v3.id},
        )
    db_session.rollback()

    # Same-case DIFFERENT-evidence supersession rejected by ORM and direct SQL
    c_v3_reloaded = db_session.query(EvidenceClaim).filter(EvidenceClaim.id == c_v3.id).first()
    c_v3_reloaded.superseded_by_claim_id = c_a2.id
    with pytest.raises(ValueError, match="superseded_by_claim_id"):
        db_session.flush()
    db_session.rollback()

    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text("UPDATE evidence_claims SET superseded_by_claim_id = :diff_ev WHERE id = :cid"),
            {"diff_ev": c_a2.id, "cid": c_v3.id},
        )
    db_session.rollback()

    # Self-supersession rejected via direct SQL
    with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)):
        db_session.execute(
            text("UPDATE evidence_claims SET superseded_by_claim_id = :cid WHERE id = :cid"),
            {"cid": c_v3.id},
        )
    db_session.rollback()


def test_startup_modes_fresh_already_2e12_and_repeated():
    """Verify startup integrity across fresh DB, already-migrated 2E.1.2 DB, and repeated startups."""
    # 1. Completely fresh database + repeated startups
    with tempfile.TemporaryDirectory() as tmpdir:
        fresh_path = Path(tmpdir) / "fresh.db"
        fresh_engine = create_engine(f"sqlite:///{fresh_path}", connect_args={"check_same_thread": False})
        try:
            for _ in range(3):
                migrate_legacy_evidence_claims_sqlite(fresh_engine)
                Base.metadata.create_all(bind=fresh_engine)
                with fresh_engine.begin() as conn:
                    install_sqlite_conflict_guards(conn)

            with fresh_engine.connect() as conn:
                fk_rows = conn.execute(text("PRAGMA foreign_key_list(evidence_claims)")).fetchall()
                fk_cols = {(r[2], r[3], r[4]) for r in fk_rows}
                # Composite supersession FK includes BOTH case_id and evidence_id
                assert ("evidence_claims", "superseded_by_claim_id", "id") in fk_cols
                assert ("evidence_claims", "evidence_id", "evidence_id") in fk_cols
                assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
                assert conn.execute(text("PRAGMA integrity_check")).fetchall() == [("ok",)]
        finally:
            fresh_engine.dispose()

        # 2. Already-migrated 2E.1.2 DB (has nullable extraction_confidence + old trigger body without evidence_id check)
        p2_path = Path(tmpdir) / "post2e12.db"
        raw = sqlite3.connect(str(p2_path))
        try:
            raw.executescript(
                """
                PRAGMA foreign_keys=ON;
                CREATE TABLE cases (id INTEGER PRIMARY KEY, case_number TEXT UNIQUE, case_name TEXT, status TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE evidence (id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE, original_filename TEXT, stored_filename TEXT UNIQUE, file_type TEXT, file_size INTEGER, mime_type TEXT, sha256_hash TEXT, processing_status TEXT, uploaded_at TEXT, UNIQUE(id, case_id));
                CREATE TABLE temporal_observations (id INTEGER PRIMARY KEY, evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE, case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE, record_index INTEGER DEFAULT 0, timestamp_raw TEXT, timestamp_type TEXT, source_field TEXT, timezone_status TEXT, timestamp_precision TEXT, alignment_status TEXT, extraction_method TEXT, confidence_score FLOAT, reliability_metadata JSON, alignment_history JSON, created_at TEXT, updated_at TEXT, UNIQUE(id, case_id, evidence_id));
                CREATE TABLE evidence_claims (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, evidence_id INTEGER NOT NULL, temporal_observation_id INTEGER,
                    claim_origin VARCHAR(32) NOT NULL, modality VARCHAR(50) NOT NULL, claim_type VARCHAR(64) NOT NULL, claim_text TEXT NOT NULL,
                    subject VARCHAR(255), predicate VARCHAR(128), object_value TEXT, polarity VARCHAR(32) NOT NULL, event_reference VARCHAR(255),
                    entities_json JSON NOT NULL, temporal_start_utc DATETIME, temporal_end_utc DATETIME, temporal_uncertainty_seconds FLOAT,
                    source_field VARCHAR(128) NOT NULL, source_location_key VARCHAR(128) NOT NULL, source_location JSON NOT NULL,
                    extraction_method VARCHAR(128) NOT NULL, extractor_version VARCHAR(64) NOT NULL,
                    extraction_confidence FLOAT, analyst_assessed_reliability FLOAT, confidence_score FLOAT,
                    verification_status VARCHAR(32) NOT NULL, investigator_attribution VARCHAR(255),
                    is_superseded BOOLEAN NOT NULL DEFAULT 0, superseded_by_claim_id INTEGER,
                    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
                );
                INSERT INTO cases VALUES (1, 'CAS-P2-1', 'Post 2E12', 'active', '2025-02-01T00:00:00Z', '2025-02-01T00:00:00Z');
                INSERT INTO evidence VALUES (10, 1, 'a.log', 'sa.log', 'LOG', 10, 'text/plain', 'h1', 'completed', '2025-02-01T00:00:00Z');
                INSERT INTO evidence VALUES (11, 1, 'b.log', 'sb.log', 'LOG', 10, 'text/plain', 'h2', 'completed', '2025-02-01T00:00:00Z');
                INSERT INTO evidence_claims VALUES (1, 1, 10, NULL, 'machine_extracted', 'log_record', 'log_event', 'Claim 1', NULL, NULL, NULL, 'affirmative', NULL, '[]', NULL, NULL, NULL, 'LOG:raw', '0', '{}', 'rule', 'v1', 0.9, NULL, NULL, 'UNVERIFIED', NULL, 0, NULL, '2025-02-01T00:00:00Z', '2025-02-01T00:00:00Z');
                INSERT INTO evidence_claims VALUES (2, 1, 11, NULL, 'machine_extracted', 'log_record', 'log_event', 'Claim 2', NULL, NULL, NULL, 'affirmative', NULL, '[]', NULL, NULL, NULL, 'LOG:raw', '0', '{}', 'rule', 'v1', 0.9, NULL, NULL, 'UNVERIFIED', NULL, 0, NULL, '2025-02-01T00:00:00Z', '2025-02-01T00:00:00Z');
                CREATE TRIGGER trg_claims_case_isolation_upd BEFORE UPDATE ON evidence_claims FOR EACH ROW BEGIN
                    SELECT RAISE(ABORT, 'old trigger');
                END;
                """
            )
            raw.commit()
        finally:
            raw.close()

        p2_engine = create_engine(f"sqlite:///{p2_path}", connect_args={"check_same_thread": False})
        try:
            for _ in range(2):
                migrate_legacy_evidence_claims_sqlite(p2_engine)
                Base.metadata.create_all(bind=p2_engine)
                with p2_engine.begin() as conn:
                    install_sqlite_conflict_guards(conn)

            with p2_engine.connect() as conn:
                # Existing rows/IDs untouched
                assert conn.execute(text("SELECT COUNT(*) FROM evidence_claims")).scalar() == 2
                # Valid same-evidence update now succeeds (proves 'old trigger' was replaced)
                conn.execute(text("UPDATE evidence_claims SET is_superseded = 0 WHERE id = 1"))
                # Refreshed trigger blocks cross-evidence supersession inside the same case!
                with pytest.raises((IntegrityError, OperationalError, sqlite3.DatabaseError)) as exc_sup:
                    conn.execute(text("UPDATE evidence_claims SET superseded_by_claim_id = 2 WHERE id = 1"))
                assert "different evidence" in str(exc_sup.value)
                assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
                assert conn.execute(text("PRAGMA integrity_check")).fetchall() == [("ok",)]
        finally:
            p2_engine.dispose()
