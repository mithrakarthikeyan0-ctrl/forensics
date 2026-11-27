# Provenance-Aware Multimodal Forensic Intelligence Framework

[![Backend Tests](https://img.shields.io/badge/Backend%20Tests-15%20Passed-brightgreen)](file:///backend/tests)
[![Frontend Build](https://img.shields.io/badge/Frontend%20Build-Passing-brightgreen)](file:///frontend)
[![Python Version](https://img.shields.io/badge/Python-3.10%20%7C%203.12%20%7C%203.14-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19.0-61dafb.svg)](https://react.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-v4.0-38b2ac.svg)](https://tailwindcss.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An AI-powered multimodal digital forensics platform engineered for verifiable evidence provenance, temporal alignment, cross-modal conflict detection, and explainable forensic intelligence.

---

## 1. Project Introduction & Problem Statement

### The Problem in Modern Digital Forensics
In contemporary judicial and cybersecurity investigations, digital evidence is rarely isolated to a single modality. Investigators are overwhelmed by disparate digital artifacts:
- **Surveillance footage & mobile videos** (visual timestamps, GPS tags, container metadata)
- **Audio wiretaps & field recordings** (audio waveforms, sampling rates, channel configurations)
- **Forensic photographs** (EXIF parameters, camera make/model, focal length)
- **Documentary evidence & logs** (PDF revisions, Word document authors, network logs, CSV dumps)

Traditional forensic workflows suffer from critical vulnerabilities:
1. **Broken Chain-of-Custody**: Evidence files are frequently copied, renamed, or modified without immediate cryptographic integrity verification.
2. **Format Spoofing**: Malicious actors rename malicious or altered payloads with innocuous file extensions (e.g., disguising an executable or corrupt file as a `.jpg`).
3. **Cross-Modal Inconsistencies**: A suspect's written testimony may claim they were at Location A at 14:00, while surveillance footage and EXIF geolocation data place their device at Location B at 14:02. Current tools analyze these media types in siloes, missing contradictory cues.
4. **Lack of Explainable Provenance**: Black-box AI tools often label media as "authentic" or "manipulated" without providing an auditable, step-by-step provenance ledger.

### The Proposed Solution
The **Provenance-Aware Multimodal Forensic Intelligence Framework** is an end-to-end investigation system designed with a strict **cryptographic integrity guarantee** and **explainable multimodal intelligence pipeline**:
- **Zero-Trust Ingestion Engine**: Immediately verifies file headers via binary magic bytes (rejecting spoofed extensions), streams files using chunk-based SHA-256 calculation (O(1) memory footprint), and stores raw evidence immutably under unique collision-resistant identifiers.
- **Automated Metadata Extraction**: Extracts deep technical metadata (EXIF tags, camera details, audio channels, video durations, PDF author metadata, document revisions) across all supported forensic formats.
- **Immutable Provenance Ledger**: Every forensic artifact is tied to a cryptographically verifiable acquisition log with timestamps, acquisition methods, and audit trails.
- **Multimodal Alignment & Graph Intelligence** *(In Development)*: Synthesizes cross-modal features into a unified temporal timeline, automatically highlighting contradictions and building an interactive evidence relationship graph.

---

## 2. System Architecture

```
forensics/
├── backend/                       # Python FastAPI Backend & Forensic Services
│   ├── app/
│   │   ├── api/                   # REST routing controllers
│   │   │   └── v1/                # Versioned API routes
│   │   │       ├── endpoints/     # Route handlers: cases, evidence, health
│   │   │       └── api.py         # Unified v1 API router
│   │   ├── core/                  # Core configurations, SQLite DB session, settings
│   │   ├── models/                # SQLAlchemy ORM models (Case, Evidence, Provenance, Log)
│   │   ├── schemas/               # Pydantic validation schemas (request/response models)
│   │   ├── services/              # Pure domain services:
│   │   │   ├── file_validator.py  # Binary magic byte signature verification & path safety
│   │   │   ├── hasher.py          # Chunked 64KB SHA-256 cryptographic hashing
│   │   │   ├── metadata_extractor.py # EXIF, WAV, MP4 atom, PDF, & DOCX XML extraction
│   │   │   └── ingestion.py       # Transactional evidence ingestion coordinator
│   │   ├── ml/                    # ML modules (multimodal embeddings, conflict detection)
│   │   └── main.py                # FastAPI ASGI application & CORS configuration
│   ├── tests/                     # Automated test suites (pytest)
│   ├── requirements.txt           # Backend Python dependencies
│   └── .env.example               # Backend environment template
├── frontend/                      # React 19 + TypeScript + Vite Web Application
│   ├── src/
│   │   ├── components/            # UI Components:
│   │   │   ├── CaseList.tsx       # Forensic cases catalog & creation modal
│   │   │   ├── CaseDetail.tsx     # Case command center & evidence manager
│   │   │   ├── EvidenceUploader.tsx # Single & bulk evidence dropzone uploader
│   │   │   ├── EvidenceTable.tsx  # Evidence ledger with live integrity verification
│   │   │   ├── MetadataModal.tsx  # Deep forensic metadata inspection viewer
│   │   │   ├── ProvenanceModal.tsx # Chain-of-custody & acquisition trail viewer
│   │   │   └── HealthStatus.tsx   # System diagnostics & service connectivity monitor
│   │   ├── services/              # Centralized API service client
│   │   ├── types/                 # Shared TypeScript interfaces
│   │   └── App.tsx                # Main application hub & view router
│   ├── package.json               # Frontend dependencies & scripts
│   └── vite.config.ts             # Vite build configuration with Tailwind CSS v4 & API proxy
├── data/                          # Evidence and dataset repositories (git-ignored)
│   ├── uploads/                   # Stored evidence artifacts organized by case
│   └── datasets/                  # Benchmark & evaluation forensic datasets
├── trained_models/                # Persisted ML model weights & embeddings (git-ignored)
├── docs/                          # Architecture blueprints & prototype documentation
├── .env.example                   # Global environment variables template
├── .gitignore                     # Production-grade git exclusion rules
└── README.md                      # Project manual & documentation
```

### Forensic Ingestion Data Flow

```mermaid
sequenceDiagram
    autonumber
    actor Investigator as Forensic Analyst
    participant UI as React Frontend
    participant API as FastAPI Ingestion Router
    participant Val as File Validator (Magic Bytes)
    participant Hash as Chunked SHA-256 Hasher
    participant Meta as Metadata Extractor
    participant Store as Secure Evidence Storage
    participant DB as SQLite Provenance Ledger

    Investigator->>UI: Upload evidence file(s) with acquisition details
    UI->>API: POST /api/cases/{case_id}/evidence (multipart/form-data)
    API->>Val: Inspect binary magic bytes & sanitize filename
    alt Invalid format or magic byte mismatch
        Val-->>API: Reject with 400 Bad Request (Security Alert)
        API-->>UI: Display rejection error & violation details
    else File validated
        Val-->>API: Approved (MIME type confirmed)
        API->>Hash: Compute SHA-256 (64KB chunks)
        Hash-->>API: Hexadecimal cryptographic digest
        API->>Meta: Extract EXIF / MP4 / WAV / PDF / DOCX metadata
        Meta-->>API: Structured forensic metadata dictionary
        API->>Store: Write raw immutable evidence file to disk
        API->>DB: Atomic transaction: Commit Evidence, Provenance, & ProcessingLog
        DB-->>API: Transaction committed (Evidence ID generated)
        API-->>UI: 201 Created (Evidence record, hash, & metadata)
        UI-->>Investigator: Display evidence in ledger with verified integrity badge
    end
```

---

## 3. Implemented Features vs Planned Roadmap

### Completed Functionality (Milestones 0 & 1)
- [x] **Zero-Trust Evidence Ingestion Engine**:
  - Binary magic byte validation inspecting true file signatures for 15+ formats (PNG, JPG, WEBP, MP4, AVI, MOV, MKV, MP3, WAV, M4A, PDF, DOCX, TXT, LOG, CSV, JSON).
  - Extension spoofing detection (rejects malicious files disguised with valid extensions).
  - Path traversal and file injection mitigation via sanitization and UUID-prefixed file paths.
- [x] **Cryptographic Provenance & Integrity**:
  - Chunked 64KB SHA-256 calculation guaranteeing constant $O(1)$ memory usage on large evidence files.
  - On-demand cryptographic hash re-verification endpoint (`GET /api/evidence/{id}/verify`) to prove zero bit-level tampering.
  - Comprehensive chain-of-custody database models tracking acquisition timestamp, acquisition method, source device, and integrity status.
- [x] **Deep Forensic Metadata Extraction**:
  - Image EXIF metadata parsing (camera make/model, exposure time, F-number, ISO, software).
  - Audio waveform and container analysis (channels, sample rate, bit depth, duration).
  - Video container inspection (MP4/MOV atom headers, duration, timescale).
  - Document metadata parsing (PDF page count, version, creator; DOCX core properties).
- [x] **Relational Case Management**:
  - Full CRUD operations for forensic cases with distinct case numbers, descriptions, and statuses.
  - Multi-file bulk evidence uploading with transactional safety (rollbacks on failure).
  - Immutable processing audit logs capturing every pipeline step.
- [x] **Modern Forensic Analyst UI**:
  - Responsive dark-mode dashboard built with React 19, TypeScript, and Tailwind CSS v4.
  - Interactive Evidence Table with inline cryptographic verification badges.
  - Dedicated forensic metadata inspection modals and chain-of-custody visualizers.
  - System diagnostics monitor reporting live database latency and backend health.
- [x] **Automated Testing Suite**:
  - 15 comprehensive backend unit and integration tests covering positive ingestion, format rejection, tampering detection, and relational cascades.
  - Production frontend build verification passing with zero TypeScript warnings.

### Planned Roadmap (Milestones 2 – 6)
- [ ] **Milestone 2**: Multimodal Feature Extraction & Semantic Embeddings (CLIP visual features, Whisper audio transcription, text dense embeddings).
- [ ] **Milestone 3**: Cross-Modal Conflict & Inconsistency Detection (temporal discrepancies, contradictory claims across text vs video).
- [ ] **Milestone 4**: Forensic Timeline Reconstruction (automated chronological sequencing across heterogeneous media timestamps).
- [ ] **Milestone 5**: Auditable Evidence Graph (interactive knowledge graph connecting suspects, devices, locations, and media).
- [ ] **Milestone 6**: Automated Forensic Report Generation (exportable PDF/JSON investigative summary reports with cryptographic proof attachments).

---

## 4. Technology Stack

| Layer | Technologies | Justification |
| :--- | :--- | :--- |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS v4, Lucide Icons | High-performance, type-safe reactive dashboard with minimal bundle size and rapid compilation. |
| **Backend** | Python 3.10+, FastAPI, Uvicorn, Pydantic v2 | Asynchronous ASGI REST API offering automatic OpenAPI documentation and strict data validation. |
| **Database & ORM** | SQLite, SQLAlchemy 2.0 | File-based, serverless, atomic SQL database ensuring portability and zero external service overhead for rapid prototyping. |
| **Integrity & Hashing** | Python `hashlib` (SHA-256), chunk-based streaming | Standard cryptographic hashing guaranteeing non-repudiation and chain-of-custody integrity. |
| **Metadata Parsers** | Standard library `wave`, `struct`, `zipfile`, `xml.etree`, pure-Python EXIF | Zero-dependency, lightweight, high-speed binary parser without external fragile dependencies. |
| **Data & ML (Upcoming)**| NumPy, pandas, scikit-learn | Proven numerical analysis and clustering foundation for temporal alignment and conflict classification. |

---

## 5. Installation & Local Setup

### Prerequisites
- **Python**: Version 3.10 or higher (compatible with 3.10, 3.11, 3.12, 3.14)
- **Node.js**: Version 18.0.0 or higher (with npm)
- **Git**

---

### Step 1: Clone Repository & Configure Environment

```bash
git clone https://github.com/mithrakarthikeyan0-ctrl/provenance-aware-multimodal-forensics.git
cd provenance-aware-multimodal-forensics

# Copy root environment variables template
cp .env.example .env
```

---

### Step 2: Backend Setup

```bash
cd backend

# Create virtual environment
python -m venv .venv

# Activate virtual environment
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Start FastAPI application
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API Base URL: [http://127.0.0.1:8000](http://127.0.0.1:8000)
- Interactive Swagger UI Docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Alternative ReDoc: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)
- Health Check: [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)

---

### Step 3: Frontend Setup

Open a separate terminal:

```bash
cd frontend

# Install node dependencies
npm install

# Start Vite development server
npm run dev
```

- Web Dashboard: [http://localhost:5173](http://localhost:5173)

---

## 6. API Reference

All routes are mounted at `/api` and `/api/v1`.

### Case Management
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/cases` | List all forensic cases with evidence counts |
| `POST` | `/api/cases` | Create a new forensic investigation case |
| `GET` | `/api/cases/{case_id}` | Retrieve specific case details and its evidence catalog |
| `PUT` | `/api/cases/{case_id}` | Update case status, name, or description |
| `DELETE` | `/api/cases/{case_id}` | Delete a case and associated evidence records |

### Evidence & Provenance Engine
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/cases/{case_id}/evidence` | Upload and ingest a single evidence artifact with provenance |
| `POST` | `/api/cases/{case_id}/evidence/bulk` | Bulk upload multiple evidence files simultaneously |
| `GET` | `/api/evidence/{evidence_id}` | Retrieve evidence details and status |
| `GET` | `/api/evidence/{evidence_id}/metadata` | Retrieve extracted EXIF, audio, video, or document metadata |
| `GET` | `/api/evidence/{evidence_id}/provenance` | Retrieve chain-of-custody acquisition trail and integrity status |
| `GET` | `/api/evidence/{evidence_id}/verify` | Perform live cryptographic SHA-256 hash re-verification |
| `GET` | `/api/evidence/{evidence_id}/download` | Download authentic stored evidence binary |
| `DELETE` | `/api/evidence/{evidence_id}` | Purge an evidence record and its underlying stored file |

### System Diagnostics
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health status, database connectivity, and timestamp |

---

## 7. Testing & Verification

### Running Backend Unit & Integration Tests
Execute the pytest suite within `backend/`:

```powershell
cd backend
$env:PYTHONPATH="."
.\.venv\Scripts\pytest -v tests
```

Expected result:
```text
tests/test_health.py::test_database_initialization PASSED                [  6%]
tests/test_health.py::test_health_check_function PASSED                  [ 13%]
tests/test_ingestion_engine.py::test_create_case_endpoint PASSED         [ 20%]
tests/test_ingestion_engine.py::test_list_and_get_case_endpoints PASSED  [ 26%]
tests/test_ingestion_engine.py::test_upload_image_evidence_endpoint PASSED [ 33%]
tests/test_ingestion_engine.py::test_upload_pdf_evidence_endpoint PASSED [ 40%]
tests/test_ingestion_engine.py::test_bulk_upload_endpoint PASSED         [ 46%]
tests/test_ingestion_engine.py::test_unsupported_file_rejection PASSED   [ 53%]
tests/test_ingestion_engine.py::test_signature_mismatch_rejection PASSED [ 60%]
tests/test_ingestion_engine.py::test_missing_case_rejection PASSED       [ 66%]
tests/test_ingestion_engine.py::test_oversized_file_rejection PASSED     [ 73%]
tests/test_ingestion_engine.py::test_verify_evidence_integrity PASSED    [ 80%]
tests/test_ingestion_engine.py::test_metadata_and_provenance_endpoints PASSED [ 86%]
tests/test_ingestion_engine.py::test_download_endpoint PASSED            [ 93%]
tests/test_ingestion_engine.py::test_database_relationships PASSED       [100%]

============================= 15 passed in 1.96s ==============================
```

### Running Frontend Production Build Verification
Execute the TypeScript type check and Vite bundler within `frontend/`:

```powershell
cd frontend
npm run build
```

Expected result:
```text
> frontend@0.0.0 build
> tsc -b && vite build

✓ built in ~500ms
```

---

## 8. Security & Data Protection Policies

1. **Immutable Storage**: Raw ingested files are stored in `data/uploads/` using randomized collision-resistant names with timestamp prefixes. The backend never alters an ingested file.
2. **Git Hygiene**: Real forensic artifacts, uploaded evidence, SQLite database binaries (`*.db`), environment credentials (`.env`), and dependencies are strictly excluded from source control.
3. **Chunk-Based Hashing**: Cryptographic digests are generated in 64KB increments, preventing out-of-memory denial-of-service vectors when ingesting large gigabyte-scale surveillance footage.
4. **Path Traversal Protection**: File paths are normalized and validated to prevent malicious directory escape attempts.

---

## 9. Current Limitations & Next Steps

### Limitations of Current Prototype
- Video metadata extraction utilizes binary atom headers; full codec/bitrate extraction will be augmented with optional FFprobe integration in environments where FFmpeg is installed.
- SQLite is utilized for localized, zero-dependency prototyping; high-concurrency production deployments will migrate to PostgreSQL.
- AI/ML features (semantic embeddings and cross-modal contradiction detection) are in active development for Milestones 2 and 3.

---

## 10. Authors & Acknowledgments

- **Lead Engineer & Researcher**: Mithra K ([@mithrakarthikeyan0-ctrl](https://github.com/mithrakarthikeyan0-ctrl))
- **Project**: Provenance-Aware Multimodal Forensic Intelligence Framework
- Developed as part of an intensive 7-day AI/ML forensic architecture initiative.
#   f o r e n s i c s  
 #   f o r e n s i c s  
 