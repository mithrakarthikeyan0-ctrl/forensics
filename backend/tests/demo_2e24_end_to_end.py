"""Reproducible 12-stage End-to-End Synthetic Demonstration for Milestone 2E.2.4.

Executes the complete Provenance-Aware Multimodal Forensic Intelligence workflow inside an
isolated temporary workspace (temporary SQLite database and temporary upload directory) so
the real project `forensics.db` and `data/uploads/` are never touched.

Synthetic Data Notice: All files, timestamps, claims, and analyst notes created by this script
are strictly synthetic test fixtures for software verification and workflow demonstration only.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import zlib

from fastapi import UploadFile


def _make_synthetic_png() -> bytes:
    """Create a valid minimal 4x4 RGB PNG in memory without external assets."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + (b"\x20\x40\x80" * 4) for _ in range(4))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_scanlines)) + chunk(b"IEND", b"")


def run_isolated_demo(seed_dir: str | None = None) -> dict:
    """Run all 12 stages in an isolated temporary database and upload vault."""
    repo_root = Path(__file__).resolve().parents[2]
    backend_dir = repo_root / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    if seed_dir is not None:
        seed_path = Path(seed_dir).resolve()
        if seed_path == repo_root.resolve() or (seed_path / "forensics.db").exists():
            raise RuntimeError("Refusing to seed inside real repository root.")
        seed_path.mkdir(parents=True, exist_ok=True)
        ctx_mgr = nullcontext(str(seed_path))
    else:
        ctx_mgr = tempfile.TemporaryDirectory(prefix="forensics_demo_2e24_")

    with ctx_mgr as tmp_dir:
        tmp_path = Path(tmp_dir)
        demo_db_path = tmp_path / "demo_2e24.db"
        demo_uploads_dir = tmp_path / "uploads"
        demo_uploads_dir.mkdir(parents=True, exist_ok=True)

        os.environ["ENVIRONMENT"] = "demo"
        os.environ["FORENSICS_REQUIRE_ISOLATED_DB"] = "1"
        os.environ["DATABASE_URL"] = f"sqlite:///{demo_db_path.as_posix()}"
        os.environ["UPLOAD_DIR"] = str(demo_uploads_dir)

        from app.api.v1.endpoints.cases import create_case, upload_evidence
        from app.api.v1.endpoints.claims import create_manual_claim_endpoint, extract_case_claims_endpoint, verify_case_claim_endpoint
        from app.api.v1.endpoints.conflicts import (
            analyze_case_conflicts_endpoint,
            get_case_conflict_detail_endpoint,
            get_case_workflow_summary_endpoint,
            list_case_conflicts_endpoint,
            review_case_conflict_endpoint,
        )
        from app.api.v1.endpoints.evidence import (
            get_evidence_provenance,
            search_embeddings,
            trigger_feature_extraction,
            verify_evidence_integrity,
        )
        from app.api.v1.endpoints.evidence import generate_embeddings_endpoint
        from app.api.v1.endpoints.relationships import generate_relationship_candidates_endpoint, verify_case_relationships_endpoint
        from app.api.v1.endpoints.temporal import (
            align_case_temporal_endpoint,
            extract_case_temporal_endpoint,
            get_case_temporal_timeline_endpoint,
        )
        from app.core.config import settings
        from app.core.database import SessionLocal, configure_database, engine, init_db
        from app.models.conflict import EvidenceRelationship
        from app.schemas.case import CaseCreate
        from app.schemas.conflict import (
            ClaimVerificationUpdate,
            ConflictAnalyzeRequest,
            ConflictReviewRequest,
            ManualClaimCreate,
        )
        from app.schemas.embedding import EmbeddingGenerateRequest, EmbeddingSearchRequest
        from app.schemas.temporal import TemporalAlignRequest

        settings.ENVIRONMENT = "demo"
        settings.DATABASE_URL = f"sqlite:///{demo_db_path.as_posix()}"
        settings.UPLOAD_DIR = str(demo_uploads_dir)
        configure_database(settings.DATABASE_URL)
        init_db()

        db = SessionLocal()
        try:
            print("=== STAGE 1: Create Synthetic Investigation Case ===")
            case = create_case(
                case_in=CaseCreate(
                    case_name="SYNTHETIC DEMO: Facility Vault Access Discrepancy",
                    case_number="CAS-DEMO-2E24-SYN",
                    description="Reproducible synthetic multimodal workflow demonstration (not real evidence).",
                ),
                db=db,
            )
            print(f"Case created: id={case.id}, number={case.case_number}")

            print("\n=== STAGE 2: Upload Multimodal Synthetic Evidence ===")
            png_bytes = _make_synthetic_png()
            img_ev = upload_evidence(
                case_id=case.id,
                file=UploadFile(
                    file=io.BytesIO(png_bytes),
                    filename="synthetic_vault_frame.png",
                    headers={"content-type": "image/png"},
                ),
                source_device="Synthetic-Cam-01",
                acquisition_method="synthetic_fixture",
                source_description="Synthetic PNG frame for workflow verification",
                db=db,
            )
            log_csv = (
                b"timestamp,device,subject,access_status,event\n"
                b"2026-09-10T14:00:00Z,Synthetic-BadgeCtrl-02,Vault-Door-Main,granted,evt_vault_sync\n"
            )
            log_ev = upload_evidence(
                case_id=case.id,
                file=UploadFile(
                    file=io.BytesIO(log_csv),
                    filename="synthetic_badge_access.log",
                    headers={"content-type": "text/plain"},
                ),
                source_device="Synthetic-BadgeCtrl-02",
                acquisition_method="synthetic_fixture",
                source_description="Synthetic badge access log record",
                db=db,
            )
            doc_txt = (
                b"SYNTHETIC INSPECTION REPORT [2026-09-10T14:00:00Z]: During automated perimeter synchronization "
                b"event evt_vault_sync, Vault-Door-Main badge access_status was recorded as denied by local relay "
                b"firmware even though central ingress telemetry logged normal facility entry verification."
            )
            doc_ev = upload_evidence(
                case_id=case.id,
                file=UploadFile(
                    file=io.BytesIO(doc_txt),
                    filename="synthetic_guard_report.txt",
                    headers={"content-type": "text/plain"},
                ),
                source_device="Synthetic-Terminal-03",
                acquisition_method="synthetic_fixture",
                source_description="Synthetic written inspection log",
                db=db,
            )
            print(f"Uploaded evidence IDs: {[img_ev.id, log_ev.id, doc_ev.id]}")

            print("\n=== STAGE 3: Cryptographic Integrity & Provenance ===")
            for ev in (img_ev, log_ev, doc_ev):
                v = verify_evidence_integrity(ev.id, db=db)
                prov = get_evidence_provenance(ev.id, db=db)
                print(f"Ev #{ev.id} ({ev.original_filename}): matches={v.matches}, integrity={prov.integrity_status}")

            print("\n=== STAGE 4: Multimodal Feature Extraction ===")
            for ev in (img_ev, log_ev, doc_ev):
                feat = trigger_feature_extraction(ev.id, db=db)
                print(f"Ev #{ev.id} features: modality={feat.modality}, status={feat.extraction_status}")

            print("\n=== STAGE 5: Text Embeddings & Case-Scoped Search ===")
            emb_res = generate_embeddings_endpoint(doc_ev.id, EmbeddingGenerateRequest(), db=db)
            search_res = search_embeddings(
                EmbeddingSearchRequest(query="Vault-Door-Main badge access", case_id=case.id, top_k=5),
                db=db,
            )
            print(
                f"Embeddings status={emb_res.status}, chunks={emb_res.embedded_chunks}/{emb_res.total_chunks}, search_matches={search_res.total_matches}"
            )

            print("\n=== STAGE 6: Temporal Extraction, Alignment & Timeline ===")
            t_ext = extract_case_temporal_endpoint(case_id=case.id, db=db)
            t_align = align_case_temporal_endpoint(case_id=case.id, payload=TemporalAlignRequest(), db=db)
            timeline = get_case_temporal_timeline_endpoint(case_id=case.id, db=db)
            print(
                f"Temporal extracted={t_ext.newly_extracted_observations}, "
                f"aligned_or_norm={timeline.aligned_or_normalized_count}/{timeline.total_observations}, "
                f"status={t_align.status_breakdown}"
            )

            print("\n=== STAGE 7: Extract & Verify Structured Claims ===")
            c_ext = extract_case_claims_endpoint(case_id=case.id, db=db)
            # Create controlled structured claims illustrating DETECTED, SUPPRESSED, and INSUFFICIENT_INFORMATION
            claim_granted = create_manual_claim_endpoint(
                case_id=case.id,
                payload=ManualClaimCreate(
                    evidence_id=log_ev.id,
                    claim_text="Synthetic badge log confirms access_status granted for Vault-Door-Main.",
                    modality="log",
                    claim_type="log_event",
                    investigator_attribution="Demo Script",
                    subject="Vault-Door-Main",
                    predicate="access_status",
                    object_value="granted",
                    polarity="affirmative",
                    event_reference="evt_vault_sync",
                    temporal_start_utc=datetime(2026, 9, 10, 14, 0, 0, tzinfo=timezone.utc),
                ),
                db=db,
            )
            verify_case_claim_endpoint(
                case.id,
                claim_granted.id,
                ClaimVerificationUpdate(
                    verification_status="VERIFIED_BY_ANALYST",
                    reviewer_attribution="Demo Script",
                ),
                db=db,
            )
            claim_denied = create_manual_claim_endpoint(
                case_id=case.id,
                payload=ManualClaimCreate(
                    evidence_id=doc_ev.id,
                    claim_text="Synthetic guard report states access_status denied for Vault-Door-Main.",
                    modality="document",
                    claim_type="document_attribute",
                    investigator_attribution="Demo Script",
                    subject="Vault-Door-Main",
                    predicate="access_status",
                    object_value="denied",
                    polarity="affirmative",
                    event_reference="evt_vault_sync",
                    temporal_start_utc=datetime(2026, 9, 10, 14, 0, 0, tzinfo=timezone.utc),
                ),
                db=db,
            )
            verify_case_claim_endpoint(
                case.id,
                claim_denied.id,
                ClaimVerificationUpdate(
                    verification_status="VERIFIED_BY_ANALYST",
                    reviewer_attribution="Demo Script",
                ),
                db=db,
            )
            claim_conditional = create_manual_claim_endpoint(
                case_id=case.id,
                payload=ManualClaimCreate(
                    evidence_id=doc_ev.id,
                    claim_text="Vault-Door-Main might have denied access if relay failed.",
                    modality="document",
                    claim_type="document_attribute",
                    investigator_attribution="Demo Script",
                    subject="Vault-Door-Main",
                    predicate="access_status",
                    object_value="denied",
                    polarity="uncertain",
                    event_reference="evt_vault_hypo",
                ),
                db=db,
            )
            claim_unstructured = create_manual_claim_endpoint(
                case_id=case.id,
                payload=ManualClaimCreate(
                    evidence_id=img_ev.id,
                    claim_text="Synthetic visual frame note without comparable attribute slot.",
                    modality="document",
                    claim_type="entity_attribute",
                    investigator_attribution="Demo Script",
                ),
                db=db,
            )
            claim_unstructured_peer = create_manual_claim_endpoint(
                case_id=case.id,
                payload=ManualClaimCreate(
                    evidence_id=doc_ev.id,
                    claim_text="Synthetic secondary note without comparable slot or timestamp.",
                    modality="document",
                    claim_type="entity_attribute",
                    investigator_attribution="Demo Script",
                ),
                db=db,
            )
            for cl in (claim_unstructured, claim_unstructured_peer):
                verify_case_claim_endpoint(
                    case.id,
                    cl.id,
                    ClaimVerificationUpdate(
                        verification_status="VERIFIED_BY_ANALYST",
                        reviewer_attribution="Demo Script",
                    ),
                    db=db,
                )
            print(f"Machine claims extracted={c_ext.newly_extracted_claims}; synthetic manual claims prepared.")

            print("\n=== STAGE 8 & 9: Screen Candidates & Verify Relationships ===")
            cand_res = generate_relationship_candidates_endpoint(case_id=case.id, db=db)
            ver_res = verify_case_relationships_endpoint(case_id=case.id, db=db)

            # Ensure explicit verified SAME_EVENT links exist for our 3 demonstration outcomes
            demo_rels = []
            pairs = [
                (claim_granted, claim_denied, "Verified SAME_EVENT pair (DETECTED expected)"),
                (claim_granted, claim_conditional, "Verified SAME_EVENT pair (SUPPRESSED expected)"),
                (claim_unstructured, claim_unstructured_peer, "Verified SAME_EVENT pair (INSUFFICIENT_INFORMATION expected)"),
            ]
            for a, b, rationale in pairs:
                ca, cb = (a, b) if a.id < b.id else (b, a)
                existing = (
                    db.query(EvidenceRelationship)
                    .filter(
                        EvidenceRelationship.case_id == case.id,
                        EvidenceRelationship.canonical_claim_a_id == ca.id,
                        EvidenceRelationship.canonical_claim_b_id == cb.id,
                    )
                    .first()
                )
                if not existing:
                    existing = EvidenceRelationship(
                        case_id=case.id,
                        source_claim_id=a.id,
                        target_claim_id=b.id,
                        canonical_claim_a_id=ca.id,
                        canonical_claim_b_id=cb.id,
                        evidence_a_id=ca.evidence_id,
                        evidence_b_id=cb.evidence_id,
                        relationship_type="SAME_EVENT",
                        link_status="RELATED",
                        matching_rationale=rationale,
                        supporting_signals={},
                        relationship_confidence=1.0,
                        review_status="CONFIRMED",
                    )
                    db.add(existing)
                    db.commit()
                    db.refresh(existing)
                demo_rels.append(existing)
            print(f"Candidates screened={cand_res.total_selected_candidates}, verified_run={ver_res.verified_count}")

            print("\n=== STAGE 10: Deterministic Conflict Analysis ===")
            an_res = analyze_case_conflicts_endpoint(
                case_id=case.id,
                payload=ConflictAnalyzeRequest(relationship_ids=[r.id for r in demo_rels]),
                db=db,
            )
            print(
                f"Detected={an_res.detected_count}, RequiresReview={an_res.requires_review_count}, "
                f"Suppressed={an_res.suppressed_count}, InsufficientInfo={an_res.insufficient_information_count}"
            )

            print("\n=== STAGE 11 & 12: Audited Analyst Review & History Inspection ===")
            detected_item = next(a for a in an_res.assessments if a.decision_state == "DETECTED")
            r1 = review_case_conflict_endpoint(
                case_id=case.id,
                conflict_id=detected_item.id,
                payload=ConflictReviewRequest(
                    review_decision="DEFERRED",
                    reviewer_attribution="Demo Investigator (Local)",
                    reviewer_notes="Deferring while verifying synthetic badge controller timezone.",
                ),
                db=db,
            )
            r2 = review_case_conflict_endpoint(
                case_id=case.id,
                conflict_id=detected_item.id,
                payload=ConflictReviewRequest(
                    review_decision="ACCEPTED",
                    reviewer_attribution="Lead Demo Analyst (Local)",
                    reviewer_notes="Confirmed synthetic access_status incompatibility across log and report.",
                ),
                db=db,
            )
            detail = get_case_conflict_detail_endpoint(case_id=case.id, conflict_id=detected_item.id, db=db)
            listed = list_case_conflicts_endpoint(case_id=case.id, db=db)
            wf = get_case_workflow_summary_endpoint(case_id=case.id, db=db)

            result_summary = {
                "case_number": case.case_number,
                "workflow_summary": wf.model_dump(),
                "conflict_overview": listed.summary.model_dump() if listed.summary else {},
                "decision_states_observed": sorted({a.decision_state for a in listed.items if a.decision_state}),
                "review_transition_chain": [
                    f"{e['previous_assessment_status']}->{e['new_assessment_status']}"
                    for e in detail.assessment.review_history
                ],
                "first_review_status": r1.new_assessment_status,
                "final_review_status": r2.new_assessment_status,
            }
            print("\n=== FINAL DEMO SUMMARY ===")
            print(json.dumps(result_summary, indent=2))
            return result_summary
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run isolated 12-stage 2E.2.4 synthetic demo.")
    parser.add_argument(
        "--seed-dir",
        default=None,
        help="Optional non-repo directory to keep demo_2e24.db and uploads for local UI preview.",
    )
    args = parser.parse_args()
    summary = run_isolated_demo(seed_dir=args.seed_dir)
    assert "DETECTED" in summary["decision_states_observed"]
    assert "SUPPRESSED" in summary["decision_states_observed"]
    assert "INSUFFICIENT_INFORMATION" in summary["decision_states_observed"]
    assert summary["review_transition_chain"] == ["OPEN->DEFERRED", "DEFERRED->ACCEPTED"]
