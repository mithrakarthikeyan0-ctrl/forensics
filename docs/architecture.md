# System Architecture & Forensic Provenance Design

## Overview
The **Provenance-Aware Multimodal Forensic Intelligence Framework** is designed to maintain cryptographic chain-of-custody and provenance tracking across heterogeneous forensic assets (documents, images, audio, video).

## Key Principles for Beginners
1. **Never mutate raw evidence**: All uploaded evidence files are immediately hashed with SHA-256 and stored in an immutable state.
2. **Modular Architecture**:
   - `core/`: Application settings and database engine singleton.
   - `models/`: Database schema definitions via SQLAlchemy.
   - `schemas/`: Pydantic data validation layer.
   - `services/`: Business logic isolated from API route handlers.
   - `api/`: REST routing and HTTP request/response handling.
3. **Auditability**: Every extraction, inference, or relationship discovered by the system must trace back to the source evidence SHA-256 hash.
