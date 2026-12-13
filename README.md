# CrossCheck

**CrossCheck — Provenance-Aware Multimodal Forensic Intelligence Framework**

[![Python Version](https://img.shields.io/badge/Python-3.10%20%7C%203.12%20%7C%203.14-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19-61dafb.svg)](https://react.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-v4-38b2ac.svg)](https://tailwindcss.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Triggers%20%2B%20FKs-003B57.svg)](https://www.sqlite.org/)

CrossCheck is an explainable, CPU-friendly multimodal digital forensics platform integrating cryptographic evidence ingestion, structural metadata extraction, MiniLM text search, CLIP visual similarity retrieval, GUM uncertainty-aware temporal alignment, provenance-preserving structured claim extraction, relationship verification, deterministic cross-modal conflict detection, and audited human analyst review.

---

## 1. Project Overview

Digital investigations routinely examine heterogeneous artifacts—images, audio/video files, documents, and system logs—side by side. CrossCheck preserves raw ingested files immutably while guiding investigators through a reproducible 12-stage workflow inside strict case isolation (`case_id`).

> **Epistemic Caution:** Automated embeddings, verified relationships, and conflict assessments are investigative indicators for human review—never standalone proof of authenticity, malicious tampering, guilt, or factual truth.

---

## 2. Problem Statement

Conventional forensic triage frequently suffers from:
1. **Unverified File Transfers & Format Spoofing**: Evidence copies can diverge from source hashes or masquerade under mismatched extensions.
2. **Siloed Modalities**: Logs, documents, and camera metadata live in separate viewers, obscuring cross-source corroboration gaps and factual incompatibilities.
3. **Uncalibrated Clock Skew & Timezone Ambiguity**: Naive timestamp comparisons across local-timezone cameras and UTC logs create false-positive inconsistencies or ignore GUM measurement uncertainty.
4. **Opaque ML Decisions**: Black-box classifiers conflate embedding similarity or OCR noise with factual contradiction without preserving provenance or analyst dissent.

---

## 3. Architecture

### Repository Structure

```text
forensics/
├── backend/
│   ├── app/
│   │   ├── api/v1/
│   │   │   ├── api.py                     # Unified router (mounted at /api & /api/v1)
│   │   │   └── endpoints/
│   │   │       ├── cases.py               # Case CRUD + evidence upload
│   │   │       ├── evidence.py            # Verify, metadata, provenance, features, MiniLM search
│   │   │       ├── image_search.py        # CLIP embedding & visual/text-to-image search
│   │   │       ├── temporal.py            # Temporal extract, clock alignment, timeline
│   │   │       ├── claims.py              # Structured/manual claims & claim verification
│   │   │       ├── relationships.py       # Candidate screening & relationship verification
│   │   │       ├── conflicts.py           # Conflict analysis, detail, audited PATCH review, workflow summary
│   │   │       └── health.py              # Service & database health endpoint
│   │   ├── core/                          # Config, SQLAlchemy engine, DB initialization & migrations
│   │   ├── models/                        # ORM schemas + SQLite composite FKs & BEFORE triggers
│   │   ├── schemas/                       # Pydantic request/response contracts & disclaimers
│   │   └── services/
│   │       ├── ingestion.py               # Magic-byte validation & 64KB chunked SHA-256 vault
│   │       ├── feature_extraction.py      # Multimodal EXIF, PDF, DOCX, WAV, MP4 & log extractors
│   │       ├── embedding_service.py       # sentence-transformers/all-MiniLM-L6-v2 (384-dim)
│   │       ├── image_embedding_service.py # openai/clip-vit-base-patch32 (512-dim)
│   │       ├── temporal/                  # Timezone normalization, OLS clock drift, GUM uncertainty
│   │       ├── claim_extractor.py         # Deterministic machine & investigator-entered claims
│   │       ├── relationship_candidate_service.py
│   │       ├── relationship_verification_service.py
│   │       └── conflict_detection_service.py # 5 deterministic evaluators + audited analyst review
│   ├── tests/                             # Isolated pytest suites & synthetic E2E benchmarks
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── components/
│       │   ├── CaseList.tsx               # Case catalog & creation modal
│       │   ├── CaseDetail.tsx             # Unified 12-stage workspace
│       │   ├── CaseWorkflowStrip.tsx      # Persisted 12-stage readiness tracker
│       │   ├── EvidenceUploader.tsx       # Drag-and-drop single & bulk ingestion
│       │   ├── EvidenceTable.tsx          # Integrity verify, features, embeddings, metadata, provenance
│       │   ├── TemporalTimeline.tsx       # Raw vs aligned UTC timeline & clock estimates
│       │   ├── ClaimsAndRelationshipsPanel.tsx # Claims, candidates & relationship verification
│       │   ├── ConflictDashboard.tsx      # Overview KPIs, filtered explorer, detail modal & audited review
│       │   ├── SearchModal.tsx            # Case-scoped MiniLM semantic search
│       │   └── VisualSearchModal.tsx      # Case-scoped CLIP visual similarity search
│       ├── services/api.ts
│       └── types/index.ts
├── docs/
│   ├── final_demo_workflow.md             # Reproducible 12-stage CrossCheck walkthrough & curl payloads
│   └── PROJECT_COMPLETION_REPORT.md       # CrossCheck final architectural & validation report
└── README.md
```

### 12-Stage Investigation Data Flow

```mermaid
flowchart LR
    A["1. Create Case"] --> B["2. Upload Evidence"]
    B --> C["3. Verify SHA-256 & Provenance"]
    C --> D["4. Extract Features"]
    D --> E["5. Generate MiniLM & CLIP Embeddings"]
    E --> F["6. Extract & Align Temporal Timeline"]
    F --> G["7. Extract & Verify Claims"]
    G --> H["8. Screen Relationship Candidates"]
    H --> I["9. Verify Candidate Relationships"]
    I --> J["10. Deterministic Conflict Analysis"]
    J --> K["11. Audited Analyst Review"]
    K --> L["12. Immutable Review History & Audit"]
```

---

## 4. Technology Stack

- **Backend**: Python 3.10–3.14, FastAPI, SQLAlchemy ORM, Pydantic v2, Uvicorn
- **Storage & Integrity**: SQLite with composite foreign keys, uniqueness constraints, and `BEFORE INSERT` / `BEFORE UPDATE` triggers enforcing strict per-case isolation
- **Retrieval & Temporal Analytics (CPU-friendly)**: `sentence-transformers/all-MiniLM-L6-v2` (pinned revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, 384-dim text vectors), `openai/clip-vit-base-patch32` (pinned revision `3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268`, 512-dim visual vectors), NumPy, deterministic OLS clock offset/drift and GUM uncertainty math
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4

---

## 5. Implemented Capabilities

1. **Zero-Trust Ingestion & Provenance Vault**: Magic-byte validation, streamed 64KB SHA-256 hashing, non-destructive upload vault (`data/uploads/case_{id}/`), integrity re-verification, and transformation logging.
2. **Multimodal Feature Extraction**: Image/EXIF parsing, PDF/DOCX extraction, audio/video headers, and structured log record parsing.
3. **Case-Scoped Semantic & Visual Retrieval**: MiniLM text chunk search and CLIP image/text-to-image search strictly bounded to `case_id` with explicit similarity-is-not-proof disclaimers.
4. **Provenance-Aware Temporal Intelligence**: Preserves `timestamp_raw`, distinguishes timezone certainty (`EXPLICIT`/`UTC` vs `UNKNOWN`/`AMBIGUOUS_LOCAL`), models linear clock drift (`ClockOffsetEstimate`), and computes combined GUM uncertainty bounds.
5. **Claim Extraction & Separation of Uncertainty**: Extracts deterministic machine claims alongside manual investigator assertions with strict separation between `extraction_confidence`, `analyst_assessed_reliability`, and `verification_status`.
6. **Candidate Screening & Relationship Verification**: Generates non-binding claim pairs (`SAME_EVIDENCE`, `SHARED_ENTITY`, `TEXT_SIMILARITY`, `VISUAL_SIMILARITY`, `TEMPORAL_PROXIMITY`, `MULTIPLE_SIGNALS`) and independently verifies `SAME_EVENT`, `SAME_ENTITY`, `SAME_DEVICE`, `CAUSAL_SEQUENCE`, and `CROSS_MODAL_REFERENCE`.
7. **Deterministic Cross-Modal Conflict Detection**: Five isolated evaluators (`temporal_conflict_detector`, `semantic_conflict_detector`, `provenance_conflict_detector`, `cross_modal_conflict_detector`, `corroboration_assessment`) producing independent `decision_state` (`DETECTED`, `REQUIRES_REVIEW`, `SUPPRESSED`, `INSUFFICIENT_INFORMATION`) and `severity` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `INFO`).
8. **Audited Analyst Review & Dashboard**: Transactional `PATCH /api/cases/{case_id}/conflicts/{conflict_id}/review` supporting `ACCEPTED`, `REJECTED`, `DEFERRED`, and `INCONCLUSIVE` transitions with append-only `review_history` preserved across automated re-analysis and detector version upgrades.

---

## 6. Installation Instructions

### Prerequisites
- Python 3.10+ (tested on Python 3.14)
- Node.js 18+ and npm
- Virtual environment in `backend/.venv` (recommended)

### Setup

```powershell
# 1. Backend environment
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Frontend dependencies
cd ..\frontend
npm install
```

---

## 7. Execution Instructions

Use an explicit isolated database and upload path for demos/previews (`ENVIRONMENT=demo` fails closed if pointing at `forensics.db` or `data/uploads/`):

```powershell
# Terminal 1: Start FastAPI backend in isolated demo mode (port 8000)
cd backend
$env:ENVIRONMENT="demo"
$env:FORENSICS_REQUIRE_ISOLATED_DB="1"
$env:DATABASE_URL="sqlite:///./demo_preview.db"
$env:UPLOAD_DIR="./demo_preview_uploads"
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: Start Vite React UI (port 5173, proxies /api -> http://127.0.0.1:8000)
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173` in a web browser, or inspect OpenAPI docs at `http://127.0.0.1:8000/docs`.

---

## 8. API Documentation

All routes are dual-mounted under `/api` and `/api/v1`.

### Cases & Evidence
| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Health check and DB status |
| `POST`, `GET` | `/api/cases`, `/api/cases/{case_id}` | Create, list, inspect cases |
| `POST` | `/api/cases/{case_id}/evidence` | Ingest evidence + SHA-256 + provenance |
| `GET` | `/api/evidence/{evidence_id}/verify` | Recalculate physical SHA-256 digest |
| `GET` | `/api/evidence/{evidence_id}/metadata`, `/provenance`, `/download` | Inspect metadata, custody ledger, raw file |
| `POST` | `/api/evidence/{evidence_id}/extract` | Extract multimodal structured features |

### Multimodal Retrieval & Temporal Alignment
| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `POST` | `/api/evidence/{evidence_id}/embeddings/generate` | Generate MiniLM text chunk embeddings |
| `POST` | `/api/evidence/embeddings/search` | Case-isolated MiniLM similarity search |
| `POST` | `/api/evidence/{evidence_id}/image-embeddings/generate` | Generate CLIP image embedding |
| `POST` | `/api/image-search/visual`, `/api/image-search/text` | Case-isolated CLIP similarity search |
| `POST` | `/api/cases/{case_id}/temporal/extract`, `/align` | Extract & clock-align timestamps |
| `GET` | `/api/cases/{case_id}/temporal/timeline`, `/clock-analysis` | Unified UTC timeline & drift models |

### Claims, Relationships & Conflict Review
| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `POST`, `GET` | `/api/cases/{case_id}/claims/extract`, `/claims` | Extract or list case claims |
| `PATCH` | `/api/cases/{case_id}/claims/{claim_id}/verification` | Explicit analyst claim verification |
| `POST`, `GET` | `/api/cases/{case_id}/relationships/candidates/generate`, `/candidates` | Screen candidate claim pairs |
| `POST`, `GET` | `/api/cases/{case_id}/relationships/verify`, `/verification` | Verify candidates deterministically |
| `POST`, `GET` | `/api/cases/{case_id}/conflicts/analyze`, `/conflicts` | Analyze conflicts & fetch overview/filtered list |
| `GET` | `/api/cases/{case_id}/conflicts/{conflict_id}` | Enriched detail (claims, evidence, timestamps, history) |
| `PATCH` | `/api/cases/{case_id}/conflicts/{conflict_id}/review` | Audited `ACCEPTED`/`REJECTED`/`DEFERRED`/`INCONCLUSIVE` review |
| `GET` | `/api/cases/{case_id}/workflow-summary` | Persisted counts across all 12 workflow stages |

---

## 9. Demo Workflow

See [`docs/final_demo_workflow.md`](docs/final_demo_workflow.md) for the complete synthetic 12-stage walkthrough, API requests, and expected outputs, or execute directly inside an isolated temporary workspace:

```powershell
.\backend\.venv\Scripts\python.exe backend/tests/demo_2e24_end_to_end.py
```

---

## 10. Testing Instructions

Automated backend tests automatically enforce strict temporary SQLite database and upload isolation via `backend/tests/conftest.py`:

```powershell
# Run full backend pytest suite
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -v --tb=short -o log_cli=false

# Run frontend TypeScript check + production bundle + oxlint
npm --prefix frontend run build
npm --prefix frontend run lint
```

---

## 11. Limitations

- **Deterministic Semantic Scope**: Contradiction rules match normalized structured claim slots (`subject`, `predicate`, `object_value`, `polarity`), curated antonyms, and single-valued mutex predicates; unconstrained free-text paraphrasing is intentionally not flagged without NLI/LLM inference.
- **Demo Reviewer Attribution**: `PATCH /review` records local self-reported `reviewer_attribution` with `attribution_authenticated=false` rather than full enterprise SSO/RBAC identity tokens.
- **SQLite Concurrency**: SQLite + temporary filesystem locking targets single-node research and investigative review; multi-analyst deployments require PostgreSQL and authenticated user sessions.
- **Synthetic Benchmarks**: Evaluation numbers reflect controlled synthetic test fixtures and do not represent real-world forensic accuracy certification.

---

## 12. Future Scope

- Optional authenticated analyst SSO/RBAC identity binding for cryptographic signing of review transitions.
- PostgreSQL + pgvector production storage migration for large-scale cross-case indexing.
- Interactive graphical timeline and relationship network visualizer over `EvidenceRelationship` and `ConflictAssessment` records.
- Courtroom-ready signed PDF/JSON forensic disclosure bundle exporter.
