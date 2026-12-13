"""Deterministic, provenance-preserving claim extraction and manual investigator claim service."""

import copy
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models.case import Case
from app.models.conflict import CLAIM_VERIFICATION_STATUSES, ClaimExtractionObservation, EvidenceClaim
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.services.temporal.timezone_normalizer import as_utc

logger = logging.getLogger(__name__)

CLAIM_EXTRACTOR_VERSION = "deterministic_claim_extractor_v1.0.0"

RULE_IMAGE_METADATA = "rule_image_metadata_v1"
RULE_DOCUMENT_METADATA = "rule_document_metadata_v1"
RULE_STRUCTURED_LOG = "rule_structured_log_v1"
RULE_PROVENANCE = "rule_provenance_v1"
RULE_TEMPORAL_OBSERVATION = "rule_temporal_observation_v1"


def _compute_temporal_bounds(
    obs: Optional[TemporalObservation],
) -> Tuple[Optional[datetime], Optional[datetime], Optional[float]]:
    """Compute [t - unc, t + unc] UTC window only when an authoritative or aligned UTC time exists."""
    if obs is None:
        return None, None, None
    eff = as_utc(obs.aligned_timestamp_utc) or as_utc(obs.timestamp_utc)
    if eff is None:
        return None, None, obs.uncertainty_seconds
    unc = float(obs.uncertainty_seconds) if obs.uncertainty_seconds is not None else 0.0
    delta = timedelta(seconds=unc)
    return eff - delta, eff + delta, obs.uncertainty_seconds


def _find_temporal_obs(
    obs_list: List[TemporalObservation],
    source_fields: Tuple[str, ...],
    record_index: Optional[int] = None,
) -> Optional[TemporalObservation]:
    """Locate matching TemporalObservation by source_field (and optional record_index)."""
    for o in obs_list:
        if o.source_field in source_fields:
            if record_index is None or o.record_index == record_index:
                return o
    if record_index is not None:
        for o in obs_list:
            if o.record_index == record_index:
                return o
    return None


def _make_machine_claim(
    evidence: Evidence,
    modality: str,
    claim_type: str,
    claim_text: str,
    source_field: str,
    extraction_method: str,
    subject: Optional[str] = None,
    predicate: Optional[str] = None,
    object_value: Optional[str] = None,
    polarity: str = "affirmative",
    event_reference: Optional[str] = None,
    entities: Optional[List[str]] = None,
    source_location_key: str = "0",
    source_location: Optional[Dict[str, Any]] = None,
    temporal_obs: Optional[TemporalObservation] = None,
    confidence_score: float = 0.85,
    extractor_version: Optional[str] = None,
) -> Dict[str, Any]:
    t_start, t_end, t_unc = _compute_temporal_bounds(temporal_obs)
    clean_entities = [str(e).strip() for e in (entities or []) if e and str(e).strip()]
    return {
        "case_id": evidence.case_id,
        "evidence_id": evidence.id,
        "temporal_observation_id": temporal_obs.id if temporal_obs else None,
        "claim_origin": "machine_extracted",
        "modality": modality,
        "claim_type": claim_type,
        "claim_text": claim_text,
        "subject": subject,
        "predicate": predicate,
        "object_value": object_value,
        "polarity": polarity,
        "event_reference": event_reference,
        "entities_json": clean_entities,
        "temporal_start_utc": t_start,
        "temporal_end_utc": t_end,
        "temporal_uncertainty_seconds": t_unc,
        "source_field": source_field,
        "source_location_key": str(source_location_key),
        "source_location": source_location or {},
        "extraction_method": extraction_method,
        "extractor_version": extractor_version or CLAIM_EXTRACTOR_VERSION,
        "extraction_confidence": float(confidence_score),
        "analyst_assessed_reliability": None,
        "confidence_score": None,
        "verification_status": "UNVERIFIED",
        "investigator_attribution": None,
        "is_superseded": False,
        "superseded_by_claim_id": None,
    }


def _extract_image_claims(
    evidence: Evidence,
    features: Dict[str, Any],
    temporal_obs_list: List[TemporalObservation],
) -> List[Dict[str, Any]]:
    """Rule 1: Deterministic claims from EXIF camera, GPS coordinates, and image timestamps."""
    claims: List[Dict[str, Any]] = []
    camera = features.get("camera") or {}
    gps = features.get("gps") or {}
    temporal = features.get("temporal") or {}

    subj = evidence.source_device or evidence.original_filename
    make = str(camera.get("make") or "").strip()
    model = str(camera.get("model") or "").strip()
    cam_label = " ".join(p for p in (make, model) if p).strip()

    if cam_label:
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="image_metadata",
                claim_type="device_identity",
                claim_text=f"EXIF metadata in '{evidence.original_filename}' records camera make/model '{cam_label}'.",
                subject=subj,
                predicate="exif_camera_make_model",
                object_value=cam_label,
                entities=[subj, cam_label],
                source_field="EXIF:CameraMakeModel",
                source_location={"source_table": "extracted_features", "json_path": "camera"},
                extraction_method=RULE_IMAGE_METADATA,
                confidence_score=0.85,
            )
        )

    lat = gps.get("latitude")
    lon = gps.get("longitude")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        alt = gps.get("altitude_meters")
        coord_str = f"lat={lat}, lon={lon}" + (f", alt_m={alt}" if alt is not None else "")
        t_gps = _find_temporal_obs(temporal_obs_list, ("EXIF:GPSTimeStamp", "EXIF:DateTimeOriginal"))
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="image_metadata",
                claim_type="location_fix",
                claim_text=f"EXIF GPS metadata in '{evidence.original_filename}' records coordinates ({coord_str}).",
                subject=cam_label or subj,
                predicate="recorded_gps_coordinates",
                object_value=coord_str,
                entities=[e for e in (subj, cam_label, coord_str) if e],
                source_field="EXIF:GPSCoordinates",
                source_location={"source_table": "extracted_features", "json_path": "gps"},
                extraction_method=RULE_IMAGE_METADATA,
                temporal_obs=t_gps,
                confidence_score=0.85,
            )
        )

    for temp_key, src_field, label in (
        ("capture_date", "EXIF:DateTimeOriginal", "EXIF capture timestamp"),
        ("digitized_date", "EXIF:DateTimeDigitized", "EXIF digitization timestamp"),
    ):
        raw_dt = temporal.get(temp_key)
        if raw_dt and str(raw_dt).strip():
            linked_obs = _find_temporal_obs(temporal_obs_list, (src_field,))
            claims.append(
                _make_machine_claim(
                    evidence=evidence,
                    modality="image_metadata",
                    claim_type="temporal_assertion",
                    claim_text=f"{label} in '{evidence.original_filename}' reports '{raw_dt}'.",
                    subject=cam_label or subj,
                    predicate=f"reported_{temp_key}",
                    object_value=str(raw_dt),
                    entities=[e for e in (subj, cam_label) if e],
                    source_field=src_field,
                    source_location={"source_table": "extracted_features", "json_path": f"temporal.{temp_key}"},
                    extraction_method=RULE_IMAGE_METADATA,
                    temporal_obs=linked_obs,
                    confidence_score=0.90 if linked_obs and linked_obs.timestamp_utc else 0.75,
                )
            )

    return claims


def _extract_document_claims(
    evidence: Evidence,
    features: Dict[str, Any],
    temporal_obs_list: List[TemporalObservation],
) -> List[Dict[str, Any]]:
    """Rule 2: Deterministic claims from PDF/DOCX/document metadata only (never arbitrary prose)."""
    claims: List[Dict[str, Any]] = []
    doc_fmt = str(features.get("format") or "").upper() or "DOCUMENT"
    subj = evidence.source_device or evidence.original_filename

    author = features.get("author")
    if author and str(author).strip():
        author_s = str(author).strip()
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="document_metadata",
                claim_type="document_attribute",
                claim_text=f"{doc_fmt} metadata in '{evidence.original_filename}' lists author '{author_s}'.",
                subject=evidence.original_filename,
                predicate="metadata_author",
                object_value=author_s,
                entities=[evidence.original_filename, author_s],
                source_field=f"{doc_fmt}:author",
                source_location={"source_table": "extracted_features", "json_path": "author"},
                extraction_method=RULE_DOCUMENT_METADATA,
                confidence_score=0.85,
            )
        )

    title = features.get("title")
    if title and str(title).strip():
        title_s = str(title).strip()
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="document_metadata",
                claim_type="document_attribute",
                claim_text=f"{doc_fmt} metadata in '{evidence.original_filename}' lists title '{title_s}'.",
                subject=evidence.original_filename,
                predicate="metadata_title",
                object_value=title_s,
                entities=[evidence.original_filename],
                source_field=f"{doc_fmt}:title",
                source_location={"source_table": "extracted_features", "json_path": "title"},
                extraction_method=RULE_DOCUMENT_METADATA,
                confidence_score=0.85,
            )
        )

    creation_dt = features.get("creation_date")
    if creation_dt and str(creation_dt).strip():
        linked_obs = _find_temporal_obs(temporal_obs_list, ("PDF:CreationDate", "DOCX:core.created"))
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="document_metadata",
                claim_type="temporal_assertion",
                claim_text=f"{doc_fmt} creation metadata in '{evidence.original_filename}' records '{creation_dt}'.",
                subject=subj,
                predicate="document_creation_date",
                object_value=str(creation_dt).strip(),
                entities=[evidence.original_filename],
                source_field=f"{doc_fmt}:creation_date",
                source_location={"source_table": "extracted_features", "json_path": "creation_date"},
                extraction_method=RULE_DOCUMENT_METADATA,
                temporal_obs=linked_obs,
                confidence_score=0.85,
            )
        )

    mod_dt = features.get("modification_date")
    if mod_dt and str(mod_dt).strip():
        linked_obs = _find_temporal_obs(temporal_obs_list, ("PDF:ModDate", "DOCX:core.modified"))
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="document_metadata",
                claim_type="temporal_assertion",
                claim_text=f"{doc_fmt} modification metadata in '{evidence.original_filename}' records '{mod_dt}'.",
                subject=subj,
                predicate="document_modification_date",
                object_value=str(mod_dt).strip(),
                entities=[evidence.original_filename],
                source_field=f"{doc_fmt}:modification_date",
                source_location={"source_table": "extracted_features", "json_path": "modification_date"},
                extraction_method=RULE_DOCUMENT_METADATA,
                temporal_obs=linked_obs,
                confidence_score=0.85,
            )
        )

    return claims


def _extract_log_claims(
    evidence: Evidence,
    features: Dict[str, Any],
    temporal_obs_list: List[TemporalObservation],
) -> List[Dict[str, Any]]:
    """Rule 3: Deterministic structured log record claims (JSON, CSV, Apache, Syslog)."""
    claims: List[Dict[str, Any]] = []
    parsed_records = features.get("parsed_records") or []
    log_fmt = str(features.get("format") or "LOG").upper()

    for idx, rec in enumerate(parsed_records):
        if not isinstance(rec, dict):
            continue
        rec_idx = rec.get("record_index", idx)
        raw_ts = rec.get("timestamp_original")
        ev_text = str(rec.get("event") or "").strip()
        src = str(rec.get("source") or "").strip() or evidence.source_device or evidence.original_filename
        raw_rec = rec.get("raw_record")

        # Skip empty/uninformative entries without inventing assertions
        if not ev_text and not raw_ts:
            continue
        if ev_text == "Unspecified Event" and not raw_ts:
            continue

        linked_obs = _find_temporal_obs(
            temporal_obs_list,
            ("LOG:json.timestamp", "LOG:csv.timestamp", "LOG:apache_clf", "LOG:syslog", "LOG:iso8601", "LOG:unix_epoch"),
            record_index=int(rec_idx) if isinstance(rec_idx, int) else idx,
        )

        # Preserve compact structured payload if JSON/CSV dict is available
        if isinstance(raw_rec, dict) and raw_rec:
            obj_repr = json.dumps(raw_rec, sort_keys=True, default=str)[:1000]
        else:
            obj_repr = ev_text[:1000] if ev_text else str(raw_ts)

        ts_note = f" at '{raw_ts}'" if raw_ts else ""
        claim_text = f"Log record #{rec_idx} ({log_fmt}) from '{src}'{ts_note}: {ev_text or obj_repr}"

        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="log_record",
                claim_type="log_event",
                claim_text=claim_text[:2000],
                subject=src,
                predicate="logged_event",
                object_value=obj_repr,
                event_reference=f"log:{evidence.id}:{rec_idx}",
                entities=[e for e in (src, evidence.original_filename) if e],
                source_field=f"LOG:{log_fmt.lower()}.record",
                source_location_key=str(rec_idx),
                source_location={
                    "source_table": "extracted_features",
                    "record_index": rec_idx,
                    "log_format": log_fmt,
                    "timestamp_original": raw_ts,
                },
                extraction_method=RULE_STRUCTURED_LOG,
                temporal_obs=linked_obs,
                confidence_score=0.95 if (raw_ts and ev_text) else 0.75,
            )
        )

    return claims


def _extract_provenance_claims(
    evidence: Evidence,
    provenance: Optional[Provenance],
) -> List[Dict[str, Any]]:
    """Rule 4: Deterministic provenance claims (never equates integrity checks with original authenticity)."""
    if provenance is None:
        return []

    claims: List[Dict[str, Any]] = []
    subj = evidence.source_device or evidence.original_filename
    acq_ts = as_utc(provenance.acquisition_timestamp)
    acq_iso = acq_ts.isoformat() if acq_ts else "unknown"

    claims.append(
        _make_machine_claim(
            evidence=evidence,
            modality="provenance",
            claim_type="provenance_record",
            claim_text=(
                f"Provenance record for '{evidence.original_filename}' specifies acquisition method "
                f"'{provenance.acquisition_method}' at '{acq_iso}'."
            ),
            subject=subj,
            predicate="acquired_via",
            object_value=f"{provenance.acquisition_method} @ {acq_iso}",
            entities=[evidence.original_filename, provenance.acquisition_method],
            source_field="PROVENANCE:acquisition",
            source_location={"source_table": "provenance", "provenance_id": provenance.id},
            extraction_method=RULE_PROVENANCE,
            confidence_score=1.0,
        )
    )

    if provenance.source_description and provenance.source_description.strip():
        desc = provenance.source_description.strip()
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="provenance",
                claim_type="provenance_record",
                claim_text=f"Acquisition description for '{evidence.original_filename}': '{desc}'.",
                subject=subj,
                predicate="acquisition_source_description",
                object_value=desc,
                entities=[evidence.original_filename],
                source_field="PROVENANCE:source_description",
                source_location={"source_table": "provenance", "provenance_id": provenance.id},
                extraction_method=RULE_PROVENANCE,
                confidence_score=0.95,
            )
        )

    claims.append(
        _make_machine_claim(
            evidence=evidence,
            modality="provenance",
            claim_type="integrity_check",
            claim_text=(
                f"Recorded post-ingestion SHA-256 integrity status for '{evidence.original_filename}' "
                f"(digest {evidence.sha256_hash[:12]}...) is '{provenance.integrity_status}'."
            ),
            subject=evidence.original_filename,
            predicate="recorded_integrity_status",
            object_value=provenance.integrity_status,
            entities=[evidence.original_filename, evidence.sha256_hash],
            source_field="PROVENANCE:integrity_status",
            source_location={"source_table": "provenance", "provenance_id": provenance.id},
            extraction_method=RULE_PROVENANCE,
            confidence_score=1.0,
        )
    )

    for idx, entry in enumerate(provenance.transformation_history or []):
        if not isinstance(entry, dict):
            continue
        stage = entry.get("stage", "unknown")
        action = entry.get("action", "unknown")
        ts_val = entry.get("timestamp", "unknown")
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="provenance",
                claim_type="provenance_record",
                claim_text=(
                    f"Chain-of-custody step #{idx} for '{evidence.original_filename}': "
                    f"stage='{stage}', action='{action}', timestamp='{ts_val}'."
                ),
                subject=evidence.original_filename,
                predicate=f"custody_step_{stage}",
                object_value=json.dumps(entry, sort_keys=True, default=str)[:1000],
                source_field="PROVENANCE:transformation_history",
                source_location_key=str(idx),
                source_location={"source_table": "provenance", "provenance_id": provenance.id, "history_index": idx},
                extraction_method=RULE_PROVENANCE,
                confidence_score=1.0,
            )
        )

    return claims


def _extract_temporal_observation_claims(
    evidence: Evidence,
    temporal_obs_list: List[TemporalObservation],
) -> List[Dict[str, Any]]:
    """Rule 5: Deterministic temporal claims linked directly to Milestone 2D TemporalObservation rows."""
    claims: List[Dict[str, Any]] = []
    for obs in temporal_obs_list:
        norm_iso = as_utc(obs.timestamp_utc).isoformat() if obs.timestamp_utc else "unresolved"
        aligned_iso = as_utc(obs.aligned_timestamp_utc).isoformat() if obs.aligned_timestamp_utc else "unresolved"
        unc_s = f"±{obs.uncertainty_seconds:.3f}s" if obs.uncertainty_seconds is not None else "n/a"

        claim_text = (
            f"Temporal observation ({obs.timestamp_type}) from {obs.source_field} in "
            f"'{evidence.original_filename}': raw='{obs.timestamp_raw}', "
            f"normalized_utc='{norm_iso}', aligned_utc='{aligned_iso}', "
            f"precision={obs.timestamp_precision}, uncertainty={unc_s}, status={obs.alignment_status}."
        )
        claims.append(
            _make_machine_claim(
                evidence=evidence,
                modality="temporal_observation",
                claim_type="temporal_assertion",
                claim_text=claim_text,
                subject=obs.source_identifier or evidence.source_device or evidence.original_filename,
                predicate=f"temporal_{obs.timestamp_type}",
                object_value=aligned_iso if aligned_iso != "unresolved" else obs.timestamp_raw,
                event_reference=f"temporal_obs:{obs.id}",
                entities=[e for e in (obs.source_identifier, evidence.original_filename) if e],
                source_field=f"TEMPORAL:{obs.source_field}",
                source_location_key=f"obs_{obs.id}",
                source_location={
                    "source_table": "temporal_observations",
                    "temporal_observation_id": obs.id,
                    "record_index": obs.record_index,
                    "timezone_status": obs.timezone_status,
                    "timestamp_precision": obs.timestamp_precision,
                    "alignment_status": obs.alignment_status,
                },
                extraction_method=RULE_TEMPORAL_OBSERVATION,
                temporal_obs=obs,
                confidence_score=float(obs.confidence_score),
            )
        )
    return claims


def extract_evidence_claims(
    db: Session,
    evidence: Evidence,
    extractor_version: Optional[str] = None,
    candidates_override: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, int]:
    """Deterministically extract and idempotently persist EvidenceClaim records for one Evidence item.

    Historical preservation policy:
    - Existing machine claims whose claim_text and source slot remain unchanged are preserved untouched
      with their original extraction_method and extractor_version provenance.
    - When a newer extractor version emits updated claim_text for an existing source slot
      (source_field, source_location_key, claim_type), historical machine claims are NEVER overwritten
      or deleted; instead a new EvidenceClaim is inserted and the obsolete row is marked
      is_superseded=True with superseded_by_claim_id pointing to the replacement.
    - When a newer extractor version stops emitting a slot emitted by an older version, the obsolete
      machine claim is marked is_superseded=True (with superseded_by_claim_id=None) and logged.
    - Manual claims (claim_origin='investigator_entered') are never modified, superseded, or deleted.
    """
    eff_version = extractor_version or CLAIM_EXTRACTOR_VERSION

    if candidates_override is not None:
        candidates = []
        for c in candidates_override:
            copy_item = dict(c)
            copy_item.setdefault("case_id", evidence.case_id)
            copy_item.setdefault("evidence_id", evidence.id)
            copy_item.setdefault("claim_origin", "machine_extracted")
            copy_item.setdefault("verification_status", "UNVERIFIED")
            copy_item.setdefault("investigator_attribution", None)
            if "extraction_confidence" not in copy_item:
                copy_item["extraction_confidence"] = copy_item.get("confidence_score")
            copy_item["analyst_assessed_reliability"] = None
            copy_item["confidence_score"] = None
            copy_item["extractor_version"] = eff_version
            copy_item.setdefault("is_superseded", False)
            copy_item.setdefault("superseded_by_claim_id", None)
            candidates.append(copy_item)
    else:
        feature_row = (
            db.query(ExtractedFeature)
            .filter(ExtractedFeature.evidence_id == evidence.id)
            .first()
        )
        provenance_row = (
            db.query(Provenance)
            .filter(Provenance.evidence_id == evidence.id)
            .first()
        )
        temporal_obs_list = (
            db.query(TemporalObservation)
            .filter(
                TemporalObservation.evidence_id == evidence.id,
                TemporalObservation.case_id == evidence.case_id,
            )
            .order_by(TemporalObservation.id.asc())
            .all()
        )

        features_data: Dict[str, Any] = (
            dict(feature_row.extracted_features or {})
            if feature_row and feature_row.extraction_status != "failed"
            else dict(evidence.extracted_metadata or {})
        )

        candidates = []
        ftype = (evidence.file_type or "").upper()
        if ftype == "IMAGE":
            candidates.extend(_extract_image_claims(evidence, features_data, temporal_obs_list))
        elif ftype == "DOCUMENT":
            candidates.extend(_extract_document_claims(evidence, features_data, temporal_obs_list))
        elif ftype == "LOG":
            candidates.extend(_extract_log_claims(evidence, features_data, temporal_obs_list))

        candidates.extend(_extract_provenance_claims(evidence, provenance_row))
        candidates.extend(_extract_temporal_observation_claims(evidence, temporal_obs_list))
        for item in candidates:
            item["extractor_version"] = eff_version

    newly_created = 0
    preserved_machine = 0
    recorded_reproductions = 0
    superseded_historical = 0
    run_ts = datetime.now(timezone.utc)

    try:
        all_machine_rows = (
            db.query(EvidenceClaim)
            .filter(
                EvidenceClaim.evidence_id == evidence.id,
                EvidenceClaim.claim_origin == "machine_extracted",
            )
            .all()
        )
        existing_obs_keys = {
            (obs_row[0], obs_row[1], obs_row[2])
            for obs_row in db.query(
                ClaimExtractionObservation.claim_id,
                ClaimExtractionObservation.extractor_version,
                ClaimExtractionObservation.extraction_method,
            )
            .filter(ClaimExtractionObservation.evidence_id == evidence.id)
            .all()
        }

        by_exact_key: Dict[Tuple[str, str, str, str], EvidenceClaim] = {}
        active_by_slot: Dict[Tuple[str, str, str], List[EvidenceClaim]] = {}
        active_rows: List[EvidenceClaim] = []

        for row in all_machine_rows:
            exact_key = (row.source_field, row.source_location_key, row.claim_type, row.claim_text)
            by_exact_key[exact_key] = row
            if not row.is_superseded:
                active_rows.append(row)
                slot_key = (row.source_field, row.source_location_key, row.claim_type)
                active_by_slot.setdefault(slot_key, []).append(row)

        matched_active_ids = set()
        seen_batch_keys = set()
        pending_inserts: List[Tuple[EvidenceClaim, List[EvidenceClaim]]] = []
        new_observations: List[ClaimExtractionObservation] = []

        for item in candidates:
            exact_key = (
                item["source_field"],
                item["source_location_key"],
                item["claim_type"],
                item["claim_text"],
            )
            if exact_key in seen_batch_keys:
                continue
            seen_batch_keys.add(exact_key)

            existing = by_exact_key.get(exact_key)
            if existing is not None:
                if existing.is_superseded:
                    existing.is_superseded = False
                    existing.superseded_by_claim_id = None
                matched_active_ids.add(existing.id)
                preserved_machine += 1

                # Record independent observation for this extractor_version/method if not already recorded
                obs_key = (existing.id, eff_version, item["extraction_method"])
                if obs_key not in existing_obs_keys:
                    existing_obs_keys.add(obs_key)
                    new_observations.append(
                        ClaimExtractionObservation(
                            case_id=evidence.case_id,
                            evidence_id=evidence.id,
                            claim_id=existing.id,
                            extractor_version=eff_version,
                            extraction_method=item["extraction_method"],
                            extraction_confidence=item.get("extraction_confidence"),
                            source_field=item["source_field"],
                            source_location=copy.deepcopy(item.get("source_location") or {}),
                            observed_at=run_ts,
                        )
                    )
                    if eff_version != existing.extractor_version:
                        recorded_reproductions += 1
                continue

            new_claim = EvidenceClaim(**item)
            slot_key = (item["source_field"], item["source_location_key"], item["claim_type"])
            to_supersede = [
                old_c
                for old_c in active_by_slot.get(slot_key, [])
                if old_c.id not in matched_active_ids
            ]
            pending_inserts.append((new_claim, to_supersede))
            newly_created += 1

        if pending_inserts:
            db.add_all([nc for nc, _ in pending_inserts])
            db.flush()
            for new_claim, to_supersede in pending_inserts:
                obs_key = (new_claim.id, new_claim.extractor_version, new_claim.extraction_method)
                if obs_key not in existing_obs_keys:
                    existing_obs_keys.add(obs_key)
                    new_observations.append(
                        ClaimExtractionObservation(
                            case_id=evidence.case_id,
                            evidence_id=evidence.id,
                            claim_id=new_claim.id,
                            extractor_version=new_claim.extractor_version,
                            extraction_method=new_claim.extraction_method,
                            extraction_confidence=new_claim.extraction_confidence,
                            source_field=new_claim.source_field,
                            source_location=copy.deepcopy(new_claim.source_location or {}),
                            observed_at=run_ts,
                        )
                    )
                for old_c in to_supersede:
                    old_c.is_superseded = True
                    old_c.superseded_by_claim_id = new_claim.id
                    matched_active_ids.add(old_c.id)
                    superseded_historical += 1

        if new_observations:
            db.add_all(new_observations)

        # Obsolete active claims from a DIFFERENT prior extractor_version that are no longer emitted
        for old_c in active_rows:
            if old_c.id not in matched_active_ids and old_c.extractor_version != eff_version:
                old_c.is_superseded = True
                old_c.superseded_by_claim_id = None
                superseded_historical += 1

        preserved_manual = (
            db.query(EvidenceClaim)
            .filter(
                EvidenceClaim.evidence_id == evidence.id,
                EvidenceClaim.claim_origin == "investigator_entered",
            )
            .count()
        )

        db.add(
            ProcessingLog(
                evidence_id=evidence.id,
                processing_stage="claim_extraction",
                status="success",
                message=(
                    f"Deterministic claim extraction ({eff_version}) for "
                    f"'{evidence.original_filename}': {newly_created} new, "
                    f"{preserved_machine} existing machine preserved, "
                    f"{recorded_reproductions} reproduction observations recorded, "
                    f"{superseded_historical} obsolete historical superseded, "
                    f"{preserved_manual} manual preserved."
                ),
            )
        )
        db.commit()
        return {
            "newly_created": newly_created,
            "preserved_machine": preserved_machine,
            "recorded_reproductions": recorded_reproductions,
            "superseded_historical": superseded_historical,
            "preserved_manual": preserved_manual,
        }
    except Exception:
        db.rollback()
        raise


def extract_case_claims(
    db: Session,
    case_id: int,
    evidence_ids: Optional[List[int]] = None,
    extractor_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Run deterministic claim extraction across a case with strict case isolation."""
    eff_version = extractor_version or CLAIM_EXTRACTOR_VERSION
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    q = db.query(Evidence).filter(Evidence.case_id == case_id)
    if evidence_ids is not None:
        if not evidence_ids:
            return {
                "case_id": case_id,
                "processed_evidence_count": 0,
                "newly_extracted_claims": 0,
                "preserved_existing_machine_claims": 0,
                "recorded_reproduction_observations": 0,
                "superseded_historical_claims": 0,
                "preserved_manual_claims": 0,
                "extractor_version": eff_version,
            }
        unique_ids = list(dict.fromkeys(evidence_ids))
        matched = q.filter(Evidence.id.in_(unique_ids)).all()
        if len(matched) != len(unique_ids):
            raise LookupError(
                f"One or more requested evidence IDs were not found in Case ID {case_id}."
            )
        evidence_items = matched
    else:
        evidence_items = q.order_by(Evidence.id.asc()).all()

    total_new = 0
    total_machine_preserved = 0
    total_reproductions = 0
    total_superseded = 0
    total_manual_preserved = 0

    for ev in evidence_items:
        counts = extract_evidence_claims(db=db, evidence=ev, extractor_version=eff_version)
        total_new += counts["newly_created"]
        total_machine_preserved += counts["preserved_machine"]
        total_reproductions += counts["recorded_reproductions"]
        total_superseded += counts["superseded_historical"]
        total_manual_preserved += counts["preserved_manual"]

    return {
        "case_id": case_id,
        "processed_evidence_count": len(evidence_items),
        "newly_extracted_claims": total_new,
        "preserved_existing_machine_claims": total_machine_preserved,
        "recorded_reproduction_observations": total_reproductions,
        "superseded_historical_claims": total_superseded,
        "preserved_manual_claims": total_manual_preserved,
        "extractor_version": eff_version,
    }


def create_manual_claim(
    db: Session,
    case_id: int,
    evidence_id: int,
    claim_text: str,
    modality: str,
    claim_type: str,
    investigator_attribution: str,
    subject: Optional[str] = None,
    predicate: Optional[str] = None,
    object_value: Optional[str] = None,
    polarity: str = "affirmative",
    event_reference: Optional[str] = None,
    entities_json: Optional[List[str]] = None,
    temporal_observation_id: Optional[int] = None,
    temporal_start_utc: Optional[datetime] = None,
    temporal_end_utc: Optional[datetime] = None,
    temporal_uncertainty_seconds: Optional[float] = None,
    source_field: str = "MANUAL:investigator_note",
    source_location: Optional[Dict[str, Any]] = None,
    analyst_assessed_reliability: Optional[float] = None,
) -> EvidenceClaim:
    """Create and persist an unverified investigator-entered claim strictly isolated to (case_id, evidence_id).

    Manual claims always initialize with verification_status='UNVERIFIED', extraction_confidence=None,
    and analyst_assessed_reliability=None unless explicitly supplied. Only an explicit verification
    action may assign VERIFIED_BY_ANALYST. investigator_attribution is recorded as self-reported text
    rather than an authenticated login identity.
    """
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    evidence = (
        db.query(Evidence)
        .filter(Evidence.id == evidence_id, Evidence.case_id == case_id)
        .first()
    )
    if not evidence:
        raise LookupError(f"Evidence ID {evidence_id} not found in Case ID {case_id}.")

    if temporal_observation_id is not None:
        obs = (
            db.query(TemporalObservation)
            .filter(
                TemporalObservation.id == temporal_observation_id,
                TemporalObservation.case_id == case_id,
            )
            .first()
        )
        if not obs:
            raise LookupError(
                f"TemporalObservation ID {temporal_observation_id} not found in Case ID {case_id}."
            )
        if obs.evidence_id != evidence_id:
            raise ValueError(
                f"TemporalObservation ID {temporal_observation_id} belongs to evidence {obs.evidence_id}, "
                f"not evidence {evidence_id}."
            )

    clean_text = claim_text.strip()
    clean_attr = investigator_attribution.strip()
    if not clean_text or not clean_attr:
        raise ValueError("claim_text and investigator_attribution must be non-empty.")

    loc_key = f"manual:{clean_attr[:48]}"
    loc_meta = dict(source_location or {})
    loc_meta.setdefault("entered_by_reported", clean_attr)
    loc_meta["attribution_kind"] = "self_reported_text"
    loc_meta["identity_authenticated"] = False

    rel_val = float(analyst_assessed_reliability) if analyst_assessed_reliability is not None else None

    try:
        claim = EvidenceClaim(
            case_id=case_id,
            evidence_id=evidence_id,
            temporal_observation_id=temporal_observation_id,
            claim_origin="investigator_entered",
            modality=modality,
            claim_type=claim_type,
            claim_text=clean_text,
            subject=subject.strip() if subject else None,
            predicate=predicate.strip() if predicate else None,
            object_value=object_value.strip() if object_value else None,
            polarity=polarity,
            event_reference=event_reference.strip() if event_reference else None,
            entities_json=[str(e).strip() for e in (entities_json or []) if str(e).strip()],
            temporal_start_utc=as_utc(temporal_start_utc),
            temporal_end_utc=as_utc(temporal_end_utc),
            temporal_uncertainty_seconds=temporal_uncertainty_seconds,
            source_field=source_field.strip(),
            source_location_key=loc_key,
            source_location=loc_meta,
            extraction_method="manual_investigator_entry",
            extractor_version="manual_v1",
            extraction_confidence=None,
            analyst_assessed_reliability=rel_val,
            confidence_score=None,
            verification_status="UNVERIFIED",
            investigator_attribution=clean_attr,
            is_superseded=False,
            superseded_by_claim_id=None,
        )
        db.add(claim)
        db.flush()

        rel_str = f"{rel_val:.2f}" if rel_val is not None else "unassigned"
        db.add(
            ProcessingLog(
                evidence_id=evidence_id,
                processing_stage="manual_claim_entry",
                status="success",
                message=(
                    f"Self-reported investigator '{clean_attr}' (unauthenticated) recorded manual claim "
                    f"#{claim.id} ({claim_type}, polarity={polarity}, status=UNVERIFIED, "
                    f"analyst_assessed_reliability={rel_str})."
                ),
            )
        )
        db.commit()
        db.refresh(claim)
        return claim
    except IntegrityError as e:
        db.rollback()
        raise ValueError(f"Duplicate or invalid manual claim for evidence {evidence_id}: {e.orig}") from e
    except Exception:
        db.rollback()
        raise


def verify_claim(
    db: Session,
    case_id: int,
    claim_id: int,
    verification_status: str,
    reviewer_attribution: str,
    verification_notes: Optional[str] = None,
    analyst_assessed_reliability: Optional[float] = None,
) -> EvidenceClaim:
    """Explicit verification action updating verification_status and persistent verification_history."""
    if verification_status not in CLAIM_VERIFICATION_STATUSES:
        raise ValueError(
            f"Invalid verification_status '{verification_status}'. Allowed: {CLAIM_VERIFICATION_STATUSES}"
        )
    clean_reviewer = (reviewer_attribution or "").strip()
    if not clean_reviewer:
        raise ValueError("reviewer_attribution must be a non-empty string.")

    claim = (
        db.query(EvidenceClaim)
        .filter(EvidenceClaim.id == claim_id, EvidenceClaim.case_id == case_id)
        .first()
    )
    if not claim:
        raise LookupError(f"Claim ID {claim_id} not found in Case ID {case_id}.")

    prev_status = claim.verification_status
    loc_meta = copy.deepcopy(dict(claim.source_location or {}))
    history = list(loc_meta.get("verification_history") or [])
    entry: Dict[str, Any] = {
        "from_status": prev_status,
        "to_status": verification_status,
        "reviewer_reported": clean_reviewer,
        "attribution_kind": "self_reported_text",
        "identity_authenticated": False,
        "notes": verification_notes.strip() if verification_notes else None,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    if analyst_assessed_reliability is not None:
        entry["analyst_assessed_reliability"] = float(analyst_assessed_reliability)
    history.append(entry)
    loc_meta["verification_history"] = history

    try:
        claim.verification_status = verification_status
        if analyst_assessed_reliability is not None:
            claim.analyst_assessed_reliability = float(analyst_assessed_reliability)
        claim.source_location = loc_meta
        flag_modified(claim, "source_location")
        db.add(
            ProcessingLog(
                evidence_id=claim.evidence_id,
                processing_stage="claim_verification",
                status="success",
                message=(
                    f"Claim #{claim.id} verification transitioned '{prev_status}' -> "
                    f"'{verification_status}' by self-reported reviewer '{clean_reviewer}' (unauthenticated)."
                ),
            )
        )
        db.commit()
        db.refresh(claim)
        return claim
    except Exception:
        db.rollback()
        raise
