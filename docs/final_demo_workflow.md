# CrossCheck — End-to-End Synthetic Demonstration Workflow (Milestone 2E.2.4)

**System:** CrossCheck — Provenance-Aware Multimodal Forensic Intelligence Framework

> **Synthetic Data Notice:** Every file, timestamp, identifier, claim, and analyst review note in this workflow is synthetic test data generated solely for software verification and system demonstration. It does **not** represent real-world forensic evidence or forensic accuracy certification.

---

## 1. Quick Automated Reproduction (Isolated Temporary Workspace)

Run the self-contained 12-stage demonstration script inside a fresh temporary SQLite database and upload directory (never modifying `forensics.db` or `data/uploads/`):

```powershell
.\backend\.venv\Scripts\python.exe backend/tests/demo_2e24_end_to_end.py
```

### Observed Output Summary

```json
{
  "case_number": "CAS-DEMO-2E24-SYN",
  "workflow_summary": {
    "case_id": 1,
    "evidence_count": 3,
    "verified_provenance_count": 3,
    "extracted_features_count": 3,
    "text_embeddings_count": 1,
    "image_embeddings_count": 0,
    "temporal_observations_count": 2,
    "aligned_temporal_count": 2,
    "claims_count": 21,
    "candidates_count": 76,
    "verified_relationships_count": 65,
    "conflicts_total_count": 6,
    "conflicts_detected_count": 2,
    "conflicts_requires_review_count": 0,
    "conflicts_suppressed_count": 3,
    "conflicts_insufficient_count": 1,
    "conflicts_reviewed_count": 1
  },
  "conflict_overview": {
    "total_current": 6,
    "detected_count": 2,
    "requires_review_count": 0,
    "suppressed_count": 3,
    "insufficient_information_count": 1,
    "open_count": 1,
    "accepted_count": 1,
    "rejected_count": 0,
    "deferred_count": 0,
    "inconclusive_count": 0
  },
  "decision_states_observed": [
    "DETECTED",
    "INSUFFICIENT_INFORMATION",
    "SUPPRESSED"
  ],
  "review_transition_chain": [
    "OPEN->DEFERRED",
    "DEFERRED->ACCEPTED"
  ],
  "first_review_status": "DEFERRED",
  "final_review_status": "ACCEPTED"
}
```

---

## 2. Step-by-Step Interactive REST API Walkthrough

Start the backend and frontend locally against an isolated demo database:

```powershell
# Terminal 1: Backend API (Port 8000, fail-closed isolated demo mode)
cd backend
$env:ENVIRONMENT="demo"
$env:FORENSICS_REQUIRE_ISOLATED_DB="1"
$env:DATABASE_URL="sqlite:///./demo_walkthrough.db"
$env:UPLOAD_DIR="./demo_uploads"
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: React Frontend (Port 5173)
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173` in your browser, or follow the API stages below (`$BASE="http://127.0.0.1:8000/api"`).

### Stage 1 — Create Investigation Case
```powershell
Invoke-RestMethod -Method POST "$BASE/cases" -ContentType "application/json" -Body '{
  "case_name": "SYNTHETIC DEMO: Facility Vault Access Discrepancy",
  "case_number": "CAS-DEMO-2E24-SYN",
  "description": "Synthetic multimodal workflow demonstration"
}'
```

### Stage 2 — Upload Evidence Assets
Upload `synthetic_vault_frame.png` (`IMAGE`), `synthetic_badge_access.log` (`LOG`), and `synthetic_guard_report.txt` (`DOCUMENT`):
```powershell
curl.exe -X POST "$BASE/cases/1/evidence" -F "file=@synthetic_badge_access.log" -F "source_device=Synthetic-BadgeCtrl-02"
curl.exe -X POST "$BASE/cases/1/evidence" -F "file=@synthetic_guard_report.txt" -F "source_device=Synthetic-Terminal-03"
```

### Stage 3 — Inspect Cryptographic Integrity & Provenance
```powershell
curl.exe "$BASE/evidence/2/verify"
curl.exe "$BASE/evidence/2/provenance"
```
Expected result: `matches: true`, `integrity_status: "verified"`, and `sha256_ingest_hash` / `sha256_recalculation` audit entries preserved in `transformation_history`.

### Stage 4 — Extract Multimodal Features
```powershell
curl.exe -X POST "$BASE/evidence/2/extract" -H "Content-Type: application/json" -d '{}'
curl.exe -X POST "$BASE/evidence/3/extract" -H "Content-Type: application/json" -d '{}'
```

### Stage 5 — Generate Embeddings & Perform Case-Scoped Search
```powershell
curl.exe -X POST "$BASE/evidence/3/embeddings/generate" -H "Content-Type: application/json" -d '{}'
Invoke-RestMethod -Method POST "$BASE/evidence/embeddings/search" -ContentType "application/json" -Body '{
  "query": "Vault-Door-Main badge access",
  "case_id": 1,
  "top_k": 5
}'
```

### Stage 6 — Extract, Align & Inspect Temporal Timeline
```powershell
curl.exe -X POST "$BASE/cases/1/temporal/extract" -H "Content-Type: application/json" -d '{}'
curl.exe -X POST "$BASE/cases/1/temporal/align" -H "Content-Type: application/json" -d '{"auto_detect_gps_anchors": true}'
curl.exe "$BASE/cases/1/temporal/timeline"
```
Expected result: `aligned_or_normalized_count: 2`, `total_observations: 2` preserving both `timestamp_raw` and `aligned_timestamp_utc`.

### Stage 7 — Extract & Verify Structured Claims
```powershell
curl.exe -X POST "$BASE/cases/1/claims/extract" -H "Content-Type: application/json" -d '{}'
```
Manual/verified claims in `demo_2e24_end_to_end.py` register:
- **Conflicting pair (`DETECTED`)**: `Vault-Door-Main` `access_status=granted` vs `access_status=denied` (`VERIFIED_BY_ANALYST`).
- **Conditional pair (`SUPPRESSED`)**: `"Vault-Door-Main might have denied access if relay failed"` (`polarity="uncertain"`).
- **Incomplete pair (`INSUFFICIENT_INFORMATION`)**: Unstructured notes lacking shared predicate/object or temporal bounds.

### Stage 8 & 9 — Screen Candidates & Verify Relationships
```powershell
curl.exe -X POST "$BASE/cases/1/relationships/candidates/generate" -H "Content-Type: application/json" -d '{}'
curl.exe -X POST "$BASE/cases/1/relationships/verify" -H "Content-Type: application/json" -d '{}'
```

### Stage 10 — Analyze Verified Relationships for Conflicts
```powershell
curl.exe -X POST "$BASE/cases/1/conflicts/analyze" -H "Content-Type: application/json" -d '{}'
curl.exe "$BASE/cases/1/conflicts?include_suppressed=true"
```
Expected outcome breakdown:
- At least one `DETECTED` semantic incompatibility (`is_conflict: true`).
- Explicit `SUPPRESSED` findings (`is_conflict: false`, `suppression_reasons: ["uncertain_conditional_or_hypothetical_claim"]`).
- Explicit `INSUFFICIENT_INFORMATION` finding (`INSUFFICIENT_CORROBORATION`, `is_conflict: false`).

### Stage 11 — Audited Analyst Review (`PATCH`)
```powershell
Invoke-RestMethod -Method PATCH "$BASE/cases/1/conflicts/{conflict_id}/review" -ContentType "application/json" -Body '{
  "review_decision": "DEFERRED",
  "reviewer_attribution": "Demo Investigator (Local)",
  "reviewer_notes": "Deferring while verifying synthetic badge controller timezone."
}'

Invoke-RestMethod -Method PATCH "$BASE/cases/1/conflicts/{conflict_id}/review" -ContentType "application/json" -Body '{
  "review_decision": "ACCEPTED",
  "reviewer_attribution": "Lead Demo Analyst (Local)",
  "reviewer_notes": "Confirmed synthetic access_status incompatibility across log and report."
}'
```

### Stage 12 — Inspect Workflow Readiness & Immutable Audit History
```powershell
curl.exe "$BASE/cases/1/conflicts/{conflict_id}"
curl.exe "$BASE/cases/1/workflow-summary"
```
Verify `review_history` retains both transitions chronologically (`OPEN->DEFERRED`, then `DEFERRED->ACCEPTED`), `assessment_status == "ACCEPTED"`, and subsequent `POST /api/cases/1/conflicts/analyze` calls preserve all analyst decisions (`preserved_analyst_decisions >= 1`).
