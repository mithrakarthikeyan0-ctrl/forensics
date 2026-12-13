# CrossCheck — System Architecture & Provenance Engine Specification

## 1. Executive Architecture Summary

**CrossCheck** (**CrossCheck — Provenance-Aware Multimodal Forensic Intelligence Framework**) is architected on a zero-trust evidence handling paradigm. Every digital artifact ingested into the platform is subjected to cryptographic fingerprinting, signature-level format verification, and automated deep metadata extraction prior to registration in the provenance ledger.

```mermaid
graph TD
    subgraph Client["Analyst Client Interface"]
        UI["React 19 Dashboard<br/>(Vite + TypeScript + Tailwind)"]
    end

    subgraph Ingestion["Evidence Ingestion Gateway (FastAPI)"]
        API["REST API Router (/api/v1)"]
        VAL["File Validation Engine<br/>(Magic Bytes & Path Safety)"]
        HASH["Cryptographic Hasher<br/>(Chunked SHA-256)"]
        META["Metadata Extractor<br/>(EXIF, MP4, WAV, PDF, DOCX)"]
        COORD["Ingestion Coordinator<br/>(Atomic Transactions)"]
    end

    subgraph Storage["Forensic Storage & Data Layer"]
        VAULT["Immutable Evidence Vault<br/>(data/uploads/case_*)"]
        LEDGER[("SQLite Provenance Ledger<br/>(forensics.db)")]
    end

    subgraph Intelligence["Multimodal AI/ML Engine (Milestone 2+)"]
        EMBED["Semantic Feature Embeddings<br/>(Vision / Audio / Text)"]
        ALIGN["Temporal Sequence Alignment"]
        CONFLICT["Cross-Modal Conflict Detection"]
        GRAPH["Auditable Evidence Graph"]
    end

    UI -->|Multipart Upload| API
    API --> VAL
    VAL -->|Valid Magic Signature| HASH
    HASH -->|SHA-256 Digest| META
    META -->|Forensic Metadata| COORD
    COORD -->|Stream Raw Binary| VAULT
    COORD -->|Commit Provenance Record| LEDGER
    LEDGER -->|Query Artifacts| EMBED
    EMBED --> ALIGN
    ALIGN --> CONFLICT
    CONFLICT --> GRAPH
    GRAPH -->|Visual Graph & Conflicts| UI
```

---

## 2. Database Entity-Relationship Model

```mermaid
erDiagram
    CASE ||--o{ EVIDENCE : "contains"
    EVIDENCE ||--|| PROVENANCE : "tracks"
    EVIDENCE ||--o{ PROCESSING_LOG : "audits"

    CASE {
        int id PK
        string case_number UK "e.g., CAS-2026-9041"
        string case_name "Descriptive title"
        string description "Investigative context"
        string status "ACTIVE, CLOSED, ARCHIVED"
        datetime created_at
        datetime updated_at
    }

    EVIDENCE {
        int id PK
        int case_id FK "References CASE.id"
        string original_filename "Preserved original name"
        string stored_filename "Sanitized UUID name"
        string file_type "IMAGE, VIDEO, AUDIO, DOCUMENT, LOG"
        int file_size "Bytes"
        string mime_type "Validated MIME signature"
        string sha256_hash UK "Cryptographic digest"
        string source_device "Device / seized location"
        datetime original_timestamp "Artifact timestamp"
        json extracted_metadata "EXIF, audio, video attributes"
        string processing_status "PENDING, PROCESSED, ERROR"
        datetime uploaded_at
    }

    PROVENANCE {
        int id PK
        int evidence_id FK "References EVIDENCE.id"
        string acquisition_method "SEIZURE, VOLUNTARY, EXTRACTION"
        datetime acquisition_timestamp "Acquisition time"
        string source_description "Investigative chain notes"
        json transformation_history "Audit trail of transformations"
        string integrity_status "VERIFIED, UNVERIFIED, COMPROMISED"
    }

    PROCESSING_LOG {
        int id PK
        int evidence_id FK "References EVIDENCE.id"
        string processing_stage "VALIDATION, HASHING, METADATA"
        string status "SUCCESS, FAILED, WARNING"
        string message "Detailed diagnostic output"
        datetime timestamp
    }
```

---

## 3. Cryptographic Verification & Chain of Custody

### Zero-Trust Ingestion Flow
1. **Magic Byte Inspection**: The validator reads the initial 8–32 bytes of the payload stream and matches against known file signatures (e.g., `89 50 4E 47 0D 0A 1A 0A` for PNG; `FF D8 FF` for JPEG; `%PDF-` for PDF; `ftyp` box for MP4).
2. **Chunked SHA-256 Fingerprinting**: Files are hashed using 64KB (`65536` byte) buffers:
   $$H = \text{SHA-256}(b_0 \mathbin{\Vert} b_1 \mathbin{\Vert} \dots \mathbin{\Vert} b_n)$$
   This ensures that even multi-gigabyte forensic disk images or CCTV dumps do not exhaust server RAM.
3. **Collision-Resistant Vaulting**: Stored files are prefixed with Unix timestamps and random UUID hex segments (`{timestamp}_{uuid}_{sanitized_basename}`) to preclude namespace collisions and directory traversal attacks.
4. **On-Demand Hash Re-Verification**: At any point during investigation, analysts can invoke the integrity check endpoint (`GET /api/evidence/{id}/verify`), which re-reads the vaulted binary from disk, re-hashes it, and performs a strict equality test against the immutable database hash:
   $$\text{Integrity} = 
   \begin{cases} 
   \text{VERIFIED} & \text{if } H_{\text{disk}} = H_{\text{db}} \\ 
   \text{COMPROMISED} & \text{if } H_{\text{disk}} \neq H_{\text{db}} 
   \end{cases}$$

---

## 4. Frontend Component Architecture

```
frontend/src/
├── components/
│   ├── CaseList.tsx           # Paginated / filterable forensic case explorer
│   ├── CreateCaseModal.tsx    # Modal dialog for initiating cases
│   ├── CaseDetail.tsx         # Detailed case dashboard with evidence summary
│   ├── EvidenceUploader.tsx   # Drag-and-drop ingestion interface (supports bulk)
│   ├── EvidenceTable.tsx      # Tabular evidence view with status badges & actions
│   ├── MetadataModal.tsx      # JSON tree viewer for raw extracted metadata
│   ├── ProvenanceModal.tsx    # Chain-of-custody timeline & acquisition details
│   └── HealthStatus.tsx       # Diagnostics card showing API latency & DB status
├── services/
│   └── api.ts                 # Type-safe Axios/fetch abstraction layer
└── types/
    └── index.ts               # Shared TypeScript schemas matching FastAPI models
```

---

## 5. Security & Isolation Boundaries

- **Local Storage Isolation**: Evidence binaries are segregated by case under `data/uploads/case_{case_id}/`.
- **Exclusion Guarantees**: `.gitignore` strictly protects evidence repositories, database files, and system credentials from accidental code commits.
- **Fail-Safe Ingestion Rollbacks**: If any phase of file writing or database transaction fails, intermediate files written to disk are purged and database transactions are rolled back.
