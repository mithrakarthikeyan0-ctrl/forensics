# Provenance-Aware Multimodal Forensic Intelligence Framework

A modular, real-world forensic intelligence system designed to ingest multimodal evidence (text, image, audio/video), track cryptographic provenance (SHA-256), extract deep metadata, resolve cross-modal contradictions, reconstruct timelines, and provide an auditable evidence graph.

---

## Architecture Overview

```
forensics/
├── backend/                  # FastAPI REST API & AI/ML backend
│   ├── app/
│   │   ├── api/              # API endpoints and route controllers
│   │   │   └── v1/           # Versioned API routes (health, evidence, etc.)
│   │   ├── core/             # Configuration, logging, database connections
│   │   ├── models/           # SQLAlchemy ORM database models
│   │   ├── schemas/          # Pydantic schemas (request/response validation)
│   │   ├── services/         # Business logic (provenance hashing, metadata)
│   │   └── ml/               # ML & multimodal pipeline modules
│   ├── tests/                # Unit and integration tests
│   └── requirements.txt      # Python dependencies
├── frontend/                 # React + Vite + TypeScript user interface
│   ├── src/                  # React components, state, and services
│   └── package.json          # Frontend dependencies & scripts
├── data/
│   ├── uploads/              # Raw ingested evidence files (excluded from git)
│   └── datasets/             # Forensic evaluation datasets (excluded from git)
├── models/                   # Saved ML model artifacts (excluded from git)
├── docs/                     # System architecture & prototype documentation
├── .env.example              # Environment variable template
└── .gitignore                # Git ignore rules for forensic project
```

---

## Tech Stack

- **Frontend**: React 19 / 18, Vite, TypeScript, Tailwind CSS
- **Backend**: Python 3.10+, FastAPI, Uvicorn
- **Database & ORM**: SQLite, SQLAlchemy 2.0+
- **Data & AI/ML**: NumPy, pandas, scikit-learn
- **Integrity & Provenance**: Cryptographic hashing (SHA-256), metadata extraction

---

## Getting Started

### Prerequisites

- **Python**: 3.10 or higher
- **Node.js**: v18.0.0 or higher
- **Git**

### 1. Environment Setup

Copy `.env.example` to `.env` in the root (and customize if needed):
```bash
cp .env.example .env
```

### 2. Backend Setup

Navigate to the `backend/` directory:
```bash
cd backend
```

Create and activate the virtual environment:
- **Windows (PowerShell)**:
  ```powershell
  python -m venv .venv
  .venv\Scripts\Activate.ps1
  ```
- **macOS / Linux**:
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  ```

Install dependencies:
```bash
pip install -r requirements.txt
```

Run the FastAPI backend server:
```bash
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
- Interactive API Docs (Swagger UI): [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Health Check: [http://127.0.0.1:8000/api/v1/health](http://127.0.0.1:8000/api/v1/health)

### 3. Frontend Setup

In a separate terminal, navigate to the `frontend/` directory:
```bash
cd frontend
npm install
npm run dev
```
Open [http://localhost:5173](http://localhost:5173) in your browser.

---

## Development Roadmap (7-Day Prototype)

- **Day 1**: Initial Project Scaffolding & Architecture (Current)
- **Day 2**: Evidence Ingestion, SHA-256 Integrity Verification, & Metadata Extraction
- **Day 3**: Multimodal Feature Extraction & Semantic Embeddings
- **Day 4**: Cross-Modal Conflict & Inconsistency Detection
- **Day 5**: Forensic Timeline Reconstruction
- **Day 6**: Auditable Evidence Graph Visualization
- **Day 7**: End-to-End System Integration & Evaluation
