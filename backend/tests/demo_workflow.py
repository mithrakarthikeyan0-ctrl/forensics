"""End-to-End Workflow Demonstration Script for Ingestion Engine Milestone.
Demonstrates:
1. Investigation case creation
2. Image evidence upload (PNG)
3. Audio evidence upload (WAV)
4. Video evidence upload (MP4)
5. Document evidence upload (PDF)
6. Extracted metadata inspection
7. SHA-256 fingerprint verification
8. Cryptographic integrity checking
9. Chain-of-custody provenance review
10. File download verification
"""

import io
import json
import os
import struct
import tempfile
import wave

from datetime import datetime, timezone
from pathlib import Path
import sys

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from fastapi import UploadFile

from app.core.config import settings
from app.core import database as core_database
from app.schemas.case import CaseCreate


def create_sample_wav() -> bytes:
    """Generate a valid PCM WAV audio byte buffer using standard library."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(2)       # Stereo
        wf.setsampwidth(2)       # 16-bit
        wf.setframerate(44100)   # 44.1 kHz
        # Write 0.25 seconds of silence/audio
        data = struct.pack("<h", 0) * (44100 // 4 * 2)
        wf.writeframes(data)
    return buffer.getvalue()


def create_sample_mp4() -> bytes:
    """Generate a minimal valid MP4 binary container with ftyp and mvhd atoms."""
    # ftyp box (24 bytes)
    ftyp_data = b"isom\x00\x00\x02\x00isomiso2mp41"
    ftyp_box = struct.pack(">I", 8 + len(ftyp_data)) + b"ftyp" + ftyp_data

    # mvhd atom inside moov box
    # version=0, flags=0, creation_time=0, mod_time=0, timescale=1000, duration=2500 (2.5s)
    mvhd_payload = b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00" + struct.pack(">II", 1000, 2500)
    mvhd_box = struct.pack(">I", 8 + len(mvhd_payload)) + b"mvhd" + mvhd_payload
    moov_box = struct.pack(">I", 8 + len(mvhd_box)) + b"moov" + mvhd_box

    return ftyp_box + moov_box


def run_demo():
    print("=" * 70)
    print("STARTING END-TO-END FORENSIC INGESTION DEMONSTRATION (ISOLATED DEMO)")
    print("=" * 70)

    with tempfile.TemporaryDirectory(prefix="forensics_demo_workflow_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        demo_db_url = f"sqlite:///{(tmp_path / 'demo_workflow.db').as_posix()}"
        demo_uploads = str(tmp_path / "uploads")
        os.environ["ENVIRONMENT"] = "demo"
        os.environ["FORENSICS_REQUIRE_ISOLATED_DB"] = "1"
        os.environ["DATABASE_URL"] = demo_db_url
        os.environ["UPLOAD_DIR"] = demo_uploads
        settings.ENVIRONMENT = "demo"
        settings.DATABASE_URL = demo_db_url
        settings.UPLOAD_DIR = demo_uploads
        core_database.configure_database(demo_db_url)

        from app.api.v1.endpoints.cases import create_case, get_case, upload_evidence
        from app.api.v1.endpoints.evidence import (
            download_evidence_file,
            get_evidence_metadata,
            get_evidence_provenance,
            verify_evidence_integrity,
        )

        # 1. Initialize Isolated Demo Database Tables
        core_database.init_db()
        db = core_database.SessionLocal()

        try:
            # Step 1: Create Investigation Case
            print("\n[STEP 1] Creating Investigation Case...")
            case_in = CaseCreate(
                case_name="Operation Red Trident - Network Breach",
                case_number=f"CASE-DEMO-{int(datetime.now(timezone.utc).timestamp())}",
                description="Forensic investigation into compromised operational servers and exfiltrated media.",
            )
            case = create_case(case_in=case_in, db=db)
            print(f" -> Created Case ID: {case.id}")
            print(f" -> Case Number: {case.case_number}")
            print(f" -> Case Name: {case.case_name}")

            # Step 2: Upload Image Evidence
            print("\n[STEP 2] Uploading Image Evidence (PNG)...")
            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x01\x80\x00\x00\x01\x00\x08\x06\x00\x00\x00\x1f\x15c4"
            img_upload = UploadFile(
                file=io.BytesIO(png_bytes),
                filename="surveillance_snapshot_vault.png",
                headers={"content-type": "image/png"},
            )
            img_ev = upload_evidence(
                case_id=case.id,
                file=img_upload,
                source_device="CCTV Camera 04-A",
                acquisition_method="bitstream_dump",
                source_description="Extracted directly from DVR drive 2",
                db=db,
            )
            print(f" -> Ingested Image: {img_ev.original_filename}")
            print(f" -> Stored As: {img_ev.stored_filename}")
            print(f" -> SHA-256: {img_ev.sha256_hash}")
            print(f" -> Extracted Dimensions: {img_ev.extracted_metadata.get('width')}x{img_ev.extracted_metadata.get('height')}")

            # Step 3: Upload Audio Evidence
            print("\n[STEP 3] Uploading Audio Evidence (WAV)...")
            wav_bytes = create_sample_wav()
            audio_upload = UploadFile(
                file=io.BytesIO(wav_bytes),
                filename="wiretap_recording_channel1.wav",
                headers={"content-type": "audio/wav"},
            )
            audio_ev = upload_evidence(
                case_id=case.id,
                file=audio_upload,
                source_device="Olympus Digital Voice Recorder",
                acquisition_method="direct_forensic_acquisition",
                source_description="Intercept recording from incident room",
                db=db,
            )
            print(f" -> Ingested Audio: {audio_ev.original_filename}")
            print(f" -> Channels: {audio_ev.extracted_metadata.get('channels')}, Sample Rate: {audio_ev.extracted_metadata.get('sample_rate')} Hz")
            print(f" -> Duration: {audio_ev.extracted_metadata.get('duration_seconds')}s")
            print(f" -> SHA-256: {audio_ev.sha256_hash}")

            # Step 4: Upload Video Evidence
            print("\n[STEP 4] Uploading Video Evidence (MP4)...")
            mp4_bytes = create_sample_mp4()
            video_upload = UploadFile(
                file=io.BytesIO(mp4_bytes),
                filename="bodycam_incident_footage.mp4",
                headers={"content-type": "video/mp4"},
            )
            video_ev = upload_evidence(
                case_id=case.id,
                file=video_upload,
                source_device="Axon Body 3",
                acquisition_method="dock_evidence_transfer",
                source_description="Officer patrol recording at server room entrance",
                db=db,
            )
            print(f" -> Ingested Video: {video_ev.original_filename}")
            print(f" -> Container: {video_ev.extracted_metadata.get('container')}")
            print(f" -> Duration: {video_ev.extracted_metadata.get('duration_seconds')}s")
            print(f" -> SHA-256: {video_ev.sha256_hash}")

            # Step 5: Upload Document Evidence
            print("\n[STEP 5] Uploading Document Evidence (PDF)...")
            pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Title (Incident Forensics Initial Report) /Author (Agent Smith) >>\nendobj\ntrailer\n<< >>\n%%EOF"
            pdf_upload = UploadFile(
                file=io.BytesIO(pdf_bytes),
                filename="incident_report_signed.pdf",
                headers={"content-type": "application/pdf"},
            )
            pdf_ev = upload_evidence(
                case_id=case.id,
                file=pdf_upload,
                source_device="Incident Response Workstation",
                acquisition_method="secure_upload",
                source_description="Signed incident handoff document",
                db=db,
            )
            print(f" -> Ingested Document: {pdf_ev.original_filename}")
            print(f" -> Title: {pdf_ev.extracted_metadata.get('title')}")
            print(f" -> Author: {pdf_ev.extracted_metadata.get('author')}")
            print(f" -> SHA-256: {pdf_ev.sha256_hash}")

            # Step 6: Verify Evidence Integrity
            print("\n[STEP 6] Testing Cryptographic Integrity Verification...")
            for ev in [img_ev, audio_ev, video_ev, pdf_ev]:
                verify_res = verify_evidence_integrity(evidence_id=ev.id, db=db)
                status_text = "VERIFIED MATCH" if verify_res.matches else "COMPROMISED"
                print(f" -> Evidence #{ev.id} ({ev.original_filename}): {status_text} | SHA-256: {verify_res.recalculated_sha256[:16]}...")
                assert verify_res.matches is True

            # Step 7: View Provenance Record
            print("\n[STEP 7] Inspecting Provenance Chain-of-Custody for Image Evidence...")
            prov = get_evidence_provenance(evidence_id=img_ev.id, db=db)
            print(f" -> Method: {prov.acquisition_method}")
            print(f" -> Status: {prov.integrity_status}")
            print(f" -> Audit Transformations: {json.dumps(prov.transformation_history, indent=2)}")

            # Step 8: Test File Download
            print("\n[STEP 8] Verifying Evidence File Download Mechanism...")
            file_resp = download_evidence_file(evidence_id=pdf_ev.id, db=db)
            file_path = Path(file_resp.path)
            print(f" -> Stored Path: {file_path}")
            print(f" -> File Exists on Disk: {file_path.exists()}")
            print(f" -> Stored File Size: {file_path.stat().st_size} bytes")
            print(f" -> Download Filename: {file_resp.filename}")
            assert file_path.exists()

            # Step 9: Verify Case State
            print("\n[STEP 9] Fetching Complete Case Details from Database...")
            case_details = get_case(case_id=case.id, db=db)
            print(f" -> Case Number: {case_details.case_number}")
            print(f" -> Total Ingested Evidence Items: {len(case_details.evidence_items)}")

            print("\n" + "=" * 70)
            print("SUCCESS: ALL WORKFLOW DEMONSTRATION STEPS COMPLETED!")
            print("=" * 70)

        finally:
            db.close()
            core_database.engine.dispose()

        
if __name__ == "__main__":
    run_demo()
