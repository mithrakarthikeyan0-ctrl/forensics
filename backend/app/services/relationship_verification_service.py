"""Case-isolated, deterministic relationship verification service (Milestone 2E.2.2).

Evaluates RelationshipCandidate pairs independently against underlying EvidenceClaim,
Evidence, Provenance, ExtractedFeature, TemporalObservation, and ClockOffsetEstimate
records. Candidate retrieval signals (e.g., MiniLM/CLIP cosine similarity or shared-entity
hits from Milestone 2E.2.1) are treated strictly as screening context, NEVER proof of
relationship.

Note on EvidenceRelationship.relationship_confidence:
    Because EvidenceRelationship.relationship_confidence is non-null in [0.0, 1.0],
    this service stores the deterministic `independent_signal_coverage_ratio`
    (verified_supporting_dimensions / evaluated_dimensions) strictly documented as a
    structural coverage indicator — NOT a calibrated probability or NLI score.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.conflict import (
    EvidenceClaim,
    EvidenceRelationship,
    RELATIONSHIP_TYPES,
    RelationshipCandidate,
    RelationshipVerification,
    VERIFICATION_DECISION_STATUSES,
)
from app.models.evidence import Evidence
from app.models.extracted_feature import ExtractedFeature
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.services.temporal.timezone_normalizer import as_utc

logger = logging.getLogger(__name__)

VERIFICATION_METHOD = "deterministic_provenance_aware_verification"
VERIFICATION_VERSION = "rel_verifier_v1.0.0"

_GENERIC_ENTITY_TOKENS = frozenset(
    {
        "unknown",
        "unspecified",
        "none",
        "null",
        "n/a",
        "na",
        "device",
        "camera",
        "document",
        "image",
        "photo",
        "picture",
        "file",
        "log",
        "logs",
        "evidence",
        "user",
        "system",
        "server",
        "host",
        "admin",
        "administrator",
        "event",
        "record",
        "entry",
        "data",
        "item",
        "artifact",
        "test",
        "manual",
        "analyst",
        "investigator",
        "detector",
    }
)

_EVENT_TEXT_STOPWORDS = _GENERIC_ENTITY_TOKENS | frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "into", "onto", "near",
        "was", "were", "are", "has", "had", "have", "reported", "recorded", "logged",
        "observed", "noted", "captured", "accessed", "door", "created", "modified",
        "lists", "exif", "metadata", "claim", "assertion", "at", "on", "in", "by", "to",
        "of", "or", "an", "as", "is", "be", "it",
    }
)

_UNRELIABLE_TIMEZONE_STATUSES = frozenset(
    {"UNKNOWN", "AMBIGUOUS_LOCAL", "NONEXISTENT_LOCAL", "INVALID"}
)
_HARD_UNRELIABLE_ALIGNMENT_STATUSES = frozenset(
    {"TIMEZONE_UNKNOWN", "INVALID_TIMESTAMP", "REVIEW_REQUIRED"}
)
_UNCALIBRATED_ALIGNMENT_STATUSES = frozenset({"INSUFFICIENT_ANCHORS", "UNPROCESSED"})
_UNRELIABLE_PRECISIONS = frozenset(
    {"YEAR_ONLY", "MONTH_ONLY", "MISSING_YEAR", "TIME_ONLY", "UNKNOWN"}
)

_EVENT_TIMESTAMP_TYPES = frozenset(
    {"capture_time", "gps_time", "event_time", "document_inline_time", "manual_temporal_bound"}
)
_LIFECYCLE_TIMESTAMP_TYPES = frozenset(
    {"digitized_time", "modify_time", "document_creation", "document_modification", "created_time", "modified_time"}
)
_SINGLE_VALUED_CONFLICT_PREDICATES = frozenset(
    {
        "exif_camera_make_model",
        "recorded_gps_coordinates",
        "metadata_author",
        "metadata_title",
        "device_id",
        "device_serial",
        "camera_model",
        "location",
        "door_location",
        "badge_status",
        "integrity_status",
        "recorded_integrity_status",
        "acquired_via",
    }
)
_FAILED_INTEGRITY_STATES = frozenset({"failed", "mismatch", "tampered", "corrupted", "invalid"})
_LOCAL_SYNTHETIC_EVENT_PREFIXES = ("log:", "temporal_obs:")


@dataclass
class VerificationConfig:
    """Configurable thresholds and behavioral options for relationship verification."""

    proposed_relationship_type: Optional[str] = None
    same_event_temporal_tolerance_seconds: float = 60.0
    causal_max_gap_seconds: float = 7200.0
    include_superseded: bool = False


@dataclass
class _ClaimTemporalSnapshot:
    """Separates original raw timestamp state from clock-aligned timestamp state."""

    state: str  # MISSING, UNRELIABLE, RAW_UTC_UNCALIBRATED, RELIABLE
    reason: Optional[str]
    raw_timestamp: Optional[str]
    timezone_original: Optional[str]
    timezone_status: Optional[str]
    raw_utc: Optional[datetime]
    aligned_utc: Optional[datetime]
    effective_utc: Optional[datetime]
    uncertainty_seconds: float
    timestamp_type: str
    timestamp_precision: Optional[str]
    alignment_status: Optional[str]
    clock_offset_seconds: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "raw_timestamp": self.raw_timestamp,
            "timezone_original": self.timezone_original,
            "timezone_status": self.timezone_status,
            "raw_utc": self.raw_utc.isoformat() if self.raw_utc else None,
            "aligned_utc": self.aligned_utc.isoformat() if self.aligned_utc else None,
            "uncertainty_seconds": round(self.uncertainty_seconds, 6),
            "timestamp_type": self.timestamp_type,
            "timestamp_precision": self.timestamp_precision,
            "alignment_status": self.alignment_status,
            "clock_offset_seconds": self.clock_offset_seconds,
        }


def _validate_case_exists(db: Session, case_id: int) -> Case:
    if case_id is None or isinstance(case_id, bool) or not isinstance(case_id, int):
        raise ValueError("A valid integer case_id is mandatory.")
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")
    return case


def _normalize_identifier(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip().split()).casefold()
    if len(cleaned) < 3 or cleaned in _GENERIC_ENTITY_TOKENS:
        return None
    return cleaned


def _extract_claim_entities_and_devices(
    claim: EvidenceClaim,
    ev: Evidence,
    feat: Optional[ExtractedFeature],
) -> Tuple[Set[str], Set[str], Set[str]]:
    """Return (non_generic_entities, non_generic_devices, dropped_generic_tokens)."""
    own_filename = " ".join((ev.original_filename or "").strip().split()).casefold()
    entities: Set[str] = set()
    devices: Set[str] = set()
    generic_dropped: Set[str] = set()

    def _classify_raw(raw_val: Optional[str], *, allow_filename_match: bool = False) -> Optional[str]:
        if not raw_val or not isinstance(raw_val, str):
            return None
        cleaned = " ".join(raw_val.strip().split()).casefold()
        if not cleaned or len(cleaned) < 3:
            return None
        if cleaned in _GENERIC_ENTITY_TOKENS:
            generic_dropped.add(cleaned)
            return None
        if not allow_filename_match and own_filename and cleaned == own_filename:
            return None
        return cleaned

    for item in claim.entities_json or []:
        tok = _classify_raw(str(item) if item is not None else None)
        if tok:
            entities.add(tok)

    subj_tok = _classify_raw(claim.subject)
    if subj_tok:
        entities.add(subj_tok)

    # Extract specific device identifiers independently
    ev_dev = _classify_raw(ev.source_device)
    if ev_dev:
        devices.add(ev_dev)
        entities.add(ev_dev)

    if claim.claim_type == "device_identity" or claim.predicate in ("exif_camera_make_model", "device_id", "device_serial"):
        obj_dev = _classify_raw(claim.object_value)
        if obj_dev:
            devices.add(obj_dev)
            entities.add(obj_dev)

    loc_dev = _classify_raw((claim.source_location or {}).get("device_id"))
    if loc_dev:
        devices.add(loc_dev)
        entities.add(loc_dev)

    if feat and isinstance(feat.extracted_features, dict):
        cam = feat.extracted_features.get("camera") or {}
        if isinstance(cam, dict):
            cam_label = " ".join(
                str(p).strip() for p in (cam.get("make"), cam.get("model")) if p and str(p).strip()
            )
            cam_tok = _classify_raw(cam_label)
            if cam_tok:
                devices.add(cam_tok)
            serial_tok = _classify_raw(cam.get("serial_number") or cam.get("body_serial_number"))
            if serial_tok:
                devices.add(serial_tok)
                entities.add(serial_tok)

    return entities, devices, generic_dropped


def _evaluate_entity_consistency(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    ev_a: Evidence,
    ev_b: Evidence,
    feat_a: Optional[ExtractedFeature],
    feat_b: Optional[ExtractedFeature],
) -> Dict[str, Any]:
    """Signal 1: Evaluate shared non-generic entities, devices, and attribute conflicts."""
    ents_a, devs_a, gen_a = _extract_claim_entities_and_devices(claim_a, ev_a, feat_a)
    ents_b, devs_b, gen_b = _extract_claim_entities_and_devices(claim_b, ev_b, feat_b)

    shared_entities = sorted(ents_a & ents_b)
    shared_devices = sorted(devs_a & devs_b)
    dropped_generic = sorted(gen_a | gen_b)

    supporting: List[Dict[str, Any]] = []
    contradictory: List[Dict[str, Any]] = []
    missing: List[str] = []

    if shared_entities:
        supporting.append(
            {
                "signal": "entity_identity_match",
                "shared_entities": shared_entities,
                "detail": f"Claims share specific non-generic entity identifier(s): {', '.join(shared_entities)}.",
            }
        )
    if shared_devices:
        supporting.append(
            {
                "signal": "device_identity_match",
                "shared_devices": shared_devices,
                "detail": f"Evidence/claims share specific device identifier(s): {', '.join(shared_devices)}.",
            }
        )
    if not shared_entities and not shared_devices:
        missing.append("No shared non-generic entity or device identifiers found across both claims.")

    # Detect explicit entity/device attribute contradictions
    entity_conflict = False
    subj_a = _normalize_identifier(claim_a.subject)
    subj_b = _normalize_identifier(claim_b.subject)
    same_subject_slot = (subj_a is not None and subj_a == subj_b) or (
        claim_a.evidence_id == claim_b.evidence_id and claim_a.claim_type == claim_b.claim_type
    )
    pred_a = (claim_a.predicate or "").strip().casefold()
    pred_b = (claim_b.predicate or "").strip().casefold()
    val_a = " ".join((claim_a.object_value or "").strip().split()).casefold()
    val_b = " ".join((claim_b.object_value or "").strip().split()).casefold()

    if same_subject_slot and pred_a and pred_a == pred_b:
        if val_a and val_b and val_a == val_b and claim_a.polarity != claim_b.polarity:
            entity_conflict = True
            contradictory.append(
                {
                    "signal": "polarity_conflict_on_entity_attribute",
                    "subject": subj_a or claim_a.subject,
                    "predicate": pred_a,
                    "detail": (
                        f"Conflicting polarity ({claim_a.polarity} vs {claim_b.polarity}) for "
                        f"{subj_a or claim_a.subject}.{pred_a}='{claim_a.object_value}'."
                    ),
                }
            )
        elif (
            val_a
            and val_b
            and val_a != val_b
            and (
                pred_a in _SINGLE_VALUED_CONFLICT_PREDICATES
                or claim_a.claim_type in ("device_identity", "location_fix", "entity_attribute", "document_attribute")
            )
        ):
            entity_conflict = True
            contradictory.append(
                {
                    "signal": "conflicting_entity_attribute_value",
                    "subject": subj_a or claim_a.subject,
                    "predicate": pred_a,
                    "value_a": claim_a.object_value,
                    "value_b": claim_b.object_value,
                    "detail": (
                        f"Conflicting attribute values for {subj_a or claim_a.subject}.{pred_a}: "
                        f"'{claim_a.object_value}' vs '{claim_b.object_value}'."
                    ),
                }
            )

    # Also detect conflicting EXIF/source device identity across claims referencing same target device slot
    if (
        claim_a.claim_type == "device_identity"
        and claim_b.claim_type == "device_identity"
        and devs_a
        and devs_b
        and not shared_devices
        and claim_a.evidence_id == claim_b.evidence_id
    ):
        entity_conflict = True
        contradictory.append(
            {
                "signal": "conflicting_device_identity_same_evidence",
                "devices_a": sorted(devs_a),
                "devices_b": sorted(devs_b),
                "detail": f"Single evidence item reports conflicting device identities: {sorted(devs_a)} vs {sorted(devs_b)}.",
            }
        )

    return {
        "shared_entities": shared_entities,
        "shared_devices": shared_devices,
        "dropped_generic_tokens": dropped_generic,
        "entity_conflict": entity_conflict,
        "supporting_observations": supporting,
        "contradictory_observations": contradictory,
        "missing_information": missing,
    }


def _extract_location_token(claim: EvidenceClaim) -> Optional[str]:
    loc = claim.source_location or {}
    for key in ("location", "zone", "room", "coordinates"):
        raw = loc.get(key)
        if raw and str(raw).strip():
            return " ".join(str(raw).strip().split()).casefold()
    if claim.claim_type == "location_fix" and claim.object_value:
        return " ".join(claim.object_value.strip().split()).casefold()
    # Extract explicit structured room/gate/zone phrases only when labeled cleanly
    m = re.search(r"\b(?:server room|building|floor|gate|zone|sector|vault)\s+[a-z0-9_-]+\b", claim.claim_text.casefold())
    if m:
        return " ".join(m.group(0).split())
    return None


def _normalize_event_ref(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    norm = " ".join(raw.strip().split()).casefold()
    if not norm or norm.startswith(_LOCAL_SYNTHETIC_EVENT_PREFIXES):
        return None
    return norm


def _evaluate_event_consistency(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
) -> Dict[str, Any]:
    """Signal 2: Evaluate event references, locations, causal sequence cues, and wording similarity trap."""
    ref_a = _normalize_event_ref(claim_a.event_reference)
    ref_b = _normalize_event_ref(claim_b.event_reference)

    explicit_event_match = bool(ref_a and ref_b and ref_a == ref_b)
    explicit_event_mismatch = bool(ref_a and ref_b and ref_a != ref_b)

    loc_a = _extract_location_token(claim_a)
    loc_b = _extract_location_token(claim_b)
    location_match = bool(loc_a and loc_b and loc_a == loc_b)
    location_conflict = bool(loc_a and loc_b and loc_a != loc_b)

    words_a = {
        tok
        for tok in re.findall(r"[a-z0-9_-]{3,}", (claim_a.claim_text or "").casefold())
        if tok not in _EVENT_TEXT_STOPWORDS
    }
    words_b = {
        tok
        for tok in re.findall(r"[a-z0-9_-]{3,}", (claim_b.claim_text or "").casefold())
        if tok not in _EVENT_TEXT_STOPWORDS
    }
    union_w = words_a | words_b
    lexical_jaccard = round(len(words_a & words_b) / len(union_w), 4) if union_w else 0.0

    # Causal cues from explicit metadata or custody/trigger/sequence predicates
    loc_meta_a = claim_a.source_location or {}
    loc_meta_b = claim_b.source_location or {}
    text_combined = f"{claim_a.predicate or ''} {claim_b.predicate or ''} {claim_a.claim_text} {claim_b.claim_text}".casefold()
    causal_cue = bool(
        loc_meta_a.get("causal_relation")
        or loc_meta_b.get("causal_relation")
        or (claim_a.modality == "provenance" and claim_b.claim_type in ("document_attribute", "temporal_assertion", "provenance_record"))
        or (claim_b.modality == "provenance" and claim_a.claim_type in ("document_attribute", "temporal_assertion", "provenance_record"))
        or re.search(
            r"\b(?:triggered|caused|followed_by|preceded|unlocked|afterwards|subsequently|resulted in|exported from|derived from|custody_step)\b",
            text_combined,
        )
    )

    supporting: List[Dict[str, Any]] = []
    contradictory: List[Dict[str, Any]] = []
    missing: List[str] = []

    if explicit_event_match:
        supporting.append(
            {
                "signal": "explicit_event_reference_match",
                "event_reference": ref_a,
                "detail": f"Both claims explicitly reference event '{ref_a}'.",
            }
        )
    elif explicit_event_mismatch:
        contradictory.append(
            {
                "signal": "distinct_event_references",
                "event_reference_a": ref_a,
                "event_reference_b": ref_b,
                "detail": f"Claims specify distinct event references ('{ref_a}' vs '{ref_b}'); recurring/separate events.",
            }
        )
    else:
        missing.append("At least one claim lacks an explicit shared event_reference.")

    if location_match:
        supporting.append(
            {
                "signal": "location_match",
                "location": loc_a,
                "detail": f"Both claims reference consistent location/coordinates '{loc_a}'.",
            }
        )
    elif location_conflict:
        contradictory.append(
            {
                "signal": "location_mismatch",
                "location_a": loc_a,
                "location_b": loc_b,
                "detail": f"Claims specify incompatible locations ('{loc_a}' vs '{loc_b}').",
            }
        )

    lexical_similarity_only = (
        lexical_jaccard >= 0.45
        and not explicit_event_match
        and not location_match
    )

    return {
        "explicit_event_match": explicit_event_match,
        "explicit_event_mismatch": explicit_event_mismatch,
        "location_match": location_match,
        "location_conflict": location_conflict,
        "lexical_jaccard": lexical_jaccard,
        "lexical_similarity_only": lexical_similarity_only,
        "causal_cue": causal_cue,
        "supporting_observations": supporting,
        "contradictory_observations": contradictory,
        "missing_information": missing,
    }


def _snapshot_claim_temporal(
    claim: EvidenceClaim,
    obs: Optional[TemporalObservation],
) -> _ClaimTemporalSnapshot:
    if claim.temporal_observation_id is not None:
        if obs is None:
            return _ClaimTemporalSnapshot(
                state="UNRELIABLE",
                reason="missing_linked_temporal_observation",
                raw_timestamp=None,
                timezone_original=None,
                timezone_status=None,
                raw_utc=None,
                aligned_utc=None,
                effective_utc=None,
                uncertainty_seconds=0.0,
                timestamp_type="unknown",
                timestamp_precision=None,
                alignment_status=None,
                clock_offset_seconds=None,
            )

        raw_utc = as_utc(obs.timestamp_utc)
        aligned_utc = as_utc(obs.aligned_timestamp_utc)
        unc = max(0.0, float(obs.uncertainty_seconds)) if obs.uncertainty_seconds is not None else 0.0
        ts_type = obs.timestamp_type or "event_time"

        if obs.timezone_status in _UNRELIABLE_TIMEZONE_STATUSES:
            return _ClaimTemporalSnapshot(
                state="UNRELIABLE",
                reason=f"unreliable_timezone:{obs.timezone_status}",
                raw_timestamp=obs.timestamp_raw,
                timezone_original=obs.timezone_original,
                timezone_status=obs.timezone_status,
                raw_utc=raw_utc,
                aligned_utc=aligned_utc,
                effective_utc=None,
                uncertainty_seconds=unc,
                timestamp_type=ts_type,
                timestamp_precision=obs.timestamp_precision,
                alignment_status=obs.alignment_status,
                clock_offset_seconds=obs.clock_offset_seconds,
            )
        if obs.alignment_status in _HARD_UNRELIABLE_ALIGNMENT_STATUSES:
            return _ClaimTemporalSnapshot(
                state="UNRELIABLE",
                reason=f"unreliable_alignment:{obs.alignment_status}",
                raw_timestamp=obs.timestamp_raw,
                timezone_original=obs.timezone_original,
                timezone_status=obs.timezone_status,
                raw_utc=raw_utc,
                aligned_utc=aligned_utc,
                effective_utc=None,
                uncertainty_seconds=unc,
                timestamp_type=ts_type,
                timestamp_precision=obs.timestamp_precision,
                alignment_status=obs.alignment_status,
                clock_offset_seconds=obs.clock_offset_seconds,
            )
        if obs.timestamp_precision in _UNRELIABLE_PRECISIONS:
            return _ClaimTemporalSnapshot(
                state="UNRELIABLE",
                reason=f"low_precision:{obs.timestamp_precision}",
                raw_timestamp=obs.timestamp_raw,
                timezone_original=obs.timezone_original,
                timezone_status=obs.timezone_status,
                raw_utc=raw_utc,
                aligned_utc=aligned_utc,
                effective_utc=None,
                uncertainty_seconds=unc,
                timestamp_type=ts_type,
                timestamp_precision=obs.timestamp_precision,
                alignment_status=obs.alignment_status,
                clock_offset_seconds=obs.clock_offset_seconds,
            )
        if obs.alignment_status in _UNCALIBRATED_ALIGNMENT_STATUSES:
            return _ClaimTemporalSnapshot(
                state="RAW_UTC_UNCALIBRATED" if raw_utc is not None else "UNRELIABLE",
                reason=f"clock_uncalibrated:{obs.alignment_status}",
                raw_timestamp=obs.timestamp_raw,
                timezone_original=obs.timezone_original,
                timezone_status=obs.timezone_status,
                raw_utc=raw_utc,
                aligned_utc=aligned_utc,
                effective_utc=raw_utc,
                uncertainty_seconds=unc,
                timestamp_type=ts_type,
                timestamp_precision=obs.timestamp_precision,
                alignment_status=obs.alignment_status,
                clock_offset_seconds=obs.clock_offset_seconds,
            )

        eff = aligned_utc or raw_utc
        if eff is None:
            return _ClaimTemporalSnapshot(
                state="UNRELIABLE",
                reason="missing_resolved_utc",
                raw_timestamp=obs.timestamp_raw,
                timezone_original=obs.timezone_original,
                timezone_status=obs.timezone_status,
                raw_utc=raw_utc,
                aligned_utc=aligned_utc,
                effective_utc=None,
                uncertainty_seconds=unc,
                timestamp_type=ts_type,
                timestamp_precision=obs.timestamp_precision,
                alignment_status=obs.alignment_status,
                clock_offset_seconds=obs.clock_offset_seconds,
            )
        return _ClaimTemporalSnapshot(
            state="RELIABLE",
            reason=None,
            raw_timestamp=obs.timestamp_raw,
            timezone_original=obs.timezone_original,
            timezone_status=obs.timezone_status,
            raw_utc=raw_utc,
            aligned_utc=aligned_utc,
            effective_utc=eff,
            uncertainty_seconds=unc,
            timestamp_type=ts_type,
            timestamp_precision=obs.timestamp_precision,
            alignment_status=obs.alignment_status,
            clock_offset_seconds=obs.clock_offset_seconds,
        )

    loc = claim.source_location or {}
    loc_tz = loc.get("timezone_status")
    loc_al = loc.get("alignment_status")
    t_start = as_utc(claim.temporal_start_utc)
    if loc_tz in _UNRELIABLE_TIMEZONE_STATUSES or loc_al in _HARD_UNRELIABLE_ALIGNMENT_STATUSES:
        return _ClaimTemporalSnapshot(
            state="UNRELIABLE",
            reason=f"unreliable_source_location_status:{loc_tz or loc_al}",
            raw_timestamp=loc.get("timestamp_original"),
            timezone_original=None,
            timezone_status=loc_tz,
            raw_utc=t_start,
            aligned_utc=None,
            effective_utc=None,
            uncertainty_seconds=max(0.0, float(claim.temporal_uncertainty_seconds or 0.0)),
            timestamp_type=loc.get("timestamp_type") or "manual_temporal_bound",
            timestamp_precision=loc.get("timestamp_precision"),
            alignment_status=loc_al,
            clock_offset_seconds=None,
        )
    if t_start is None:
        return _ClaimTemporalSnapshot(
            state="MISSING",
            reason="no_temporal_data",
            raw_timestamp=None,
            timezone_original=None,
            timezone_status=None,
            raw_utc=None,
            aligned_utc=None,
            effective_utc=None,
            uncertainty_seconds=0.0,
            timestamp_type="none",
            timestamp_precision=None,
            alignment_status=None,
            clock_offset_seconds=None,
        )
    unc = max(0.0, float(claim.temporal_uncertainty_seconds or 0.0))
    return _ClaimTemporalSnapshot(
        state="RELIABLE",
        reason=None,
        raw_timestamp=loc.get("timestamp_original") or t_start.isoformat(),
        timezone_original="UTC",
        timezone_status=loc_tz or "UTC",
        raw_utc=t_start,
        aligned_utc=t_start,
        effective_utc=t_start,
        uncertainty_seconds=unc,
        timestamp_type=loc.get("timestamp_type") or "manual_temporal_bound",
        timestamp_precision=loc.get("timestamp_precision") or "SECOND",
        alignment_status=loc_al or "NORMALIZED",
        clock_offset_seconds=None,
    )


def _are_timestamp_types_compatible(type_a: str, type_b: str) -> bool:
    if type_a == type_b:
        return True
    if type_a in _EVENT_TIMESTAMP_TYPES and type_b in _EVENT_TIMESTAMP_TYPES:
        return True
    if type_a in _LIFECYCLE_TIMESTAMP_TYPES and type_b in _LIFECYCLE_TIMESTAMP_TYPES:
        return True
    return False


def _evaluate_temporal_consistency(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    obs_a: Optional[TemporalObservation],
    obs_b: Optional[TemporalObservation],
    cfg: VerificationConfig,
) -> Dict[str, Any]:
    """Signal 3: Independently compare temporal intervals while preserving raw vs aligned timestamps."""
    snap_a = _snapshot_claim_temporal(claim_a, obs_a)
    snap_b = _snapshot_claim_temporal(claim_b, obs_b)

    supporting: List[Dict[str, Any]] = []
    contradictory: List[Dict[str, Any]] = []
    missing: List[str] = []

    if snap_a.state == "MISSING" or snap_b.state == "MISSING":
        missing.append("One or both claims lack timestamp observations (not treated as rejection).")
    if snap_a.state == "UNRELIABLE":
        missing.append(f"Source claim temporal state is unreliable ({snap_a.reason}); withheld from temporal proof.")
    if snap_b.state == "UNRELIABLE":
        missing.append(f"Target claim temporal state is unreliable ({snap_b.reason}); withheld from temporal proof.")
    if snap_a.state == "RAW_UTC_UNCALIBRATED" or snap_b.state == "RAW_UTC_UNCALIBRATED":
        missing.append("At least one claim uses raw UTC without clock-offset calibration; clock skew remains uncertain.")

    both_reliable = snap_a.state == "RELIABLE" and snap_b.state == "RELIABLE"
    temporal_state = "INDETERMINATE"
    intervals_overlap = False
    edge_gap_seconds: Optional[float] = None
    midpoint_delta_seconds: Optional[float] = None
    combined_uncertainty_seconds = snap_a.uncertainty_seconds + snap_b.uncertainty_seconds
    strict_causal_order = False
    causal_direction: Optional[str] = None
    types_compatible = False

    if both_reliable and snap_a.effective_utc is not None and snap_b.effective_utc is not None:
        from datetime import timedelta

        a_start = snap_a.effective_utc - timedelta(seconds=snap_a.uncertainty_seconds)
        a_end = snap_a.effective_utc + timedelta(seconds=snap_a.uncertainty_seconds)
        b_start = snap_b.effective_utc - timedelta(seconds=snap_b.uncertainty_seconds)
        b_end = snap_b.effective_utc + timedelta(seconds=snap_b.uncertainty_seconds)

        intervals_overlap = b_start <= a_end and a_start <= b_end
        if intervals_overlap:
            edge_gap_seconds = 0.0
        elif a_end < b_start:
            edge_gap_seconds = (b_start - a_end).total_seconds()
        else:
            edge_gap_seconds = (a_start - b_end).total_seconds()

        midpoint_delta_seconds = abs((snap_b.effective_utc - snap_a.effective_utc).total_seconds())
        types_compatible = _are_timestamp_types_compatible(snap_a.timestamp_type, snap_b.timestamp_type)

        if intervals_overlap or edge_gap_seconds <= cfg.same_event_temporal_tolerance_seconds:
            temporal_state = "COMPATIBLE_SIMULTANEOUS"
            supporting.append(
                {
                    "signal": "temporal_interval_compatible",
                    "intervals_overlap": intervals_overlap,
                    "edge_gap_seconds": round(edge_gap_seconds, 3),
                    "combined_uncertainty_seconds": round(combined_uncertainty_seconds, 3),
                    "detail": (
                        f"Aligned/normalized UTC intervals {'overlap' if intervals_overlap else f'are within {edge_gap_seconds:.1f}s'} "
                        f"(combined uncertainty ±{combined_uncertainty_seconds:.1f}s)."
                    ),
                }
            )
        else:
            temporal_state = "NON_OVERLAPPING_SEPARATED"
            if not intervals_overlap and a_end < b_start and edge_gap_seconds <= cfg.causal_max_gap_seconds:
                strict_causal_order = True
                causal_direction = "A_BEFORE_B"
            elif not intervals_overlap and b_end < a_start and edge_gap_seconds <= cfg.causal_max_gap_seconds:
                strict_causal_order = True
                causal_direction = "B_BEFORE_A"
            contradictory.append(
                {
                    "signal": "non_overlapping_reliable_timestamps",
                    "edge_gap_seconds": round(edge_gap_seconds, 3),
                    "combined_uncertainty_seconds": round(combined_uncertainty_seconds, 3),
                    "detail": (
                        f"Reliable aligned/normalized UTC intervals are separated by {edge_gap_seconds:.1f}s "
                        f"outside combined uncertainty (±{combined_uncertainty_seconds:.1f}s)."
                    ),
                }
            )
    elif snap_a.state in ("MISSING", "UNRELIABLE") or snap_b.state in ("MISSING", "UNRELIABLE"):
        temporal_state = "MISSING_OR_UNRELIABLE"
    elif snap_a.state == "RAW_UTC_UNCALIBRATED" or snap_b.state == "RAW_UTC_UNCALIBRATED":
        temporal_state = "UNCALIBRATED_RAW_ONLY"

    return {
        "temporal_state": temporal_state,
        "both_reliable": both_reliable,
        "has_unreliable_timestamp": snap_a.state == "UNRELIABLE" or snap_b.state == "UNRELIABLE",
        "has_missing_timestamp": snap_a.state == "MISSING" or snap_b.state == "MISSING",
        "intervals_overlap": intervals_overlap,
        "edge_gap_seconds": round(edge_gap_seconds, 3) if edge_gap_seconds is not None else None,
        "midpoint_delta_seconds": round(midpoint_delta_seconds, 3) if midpoint_delta_seconds is not None else None,
        "combined_uncertainty_seconds": round(combined_uncertainty_seconds, 3),
        "strict_causal_order": strict_causal_order,
        "causal_direction": causal_direction,
        "compatible_timestamp_types": types_compatible,
        "source_temporal": snap_a.to_dict(),
        "target_temporal": snap_b.to_dict(),
        "supporting_observations": supporting,
        "contradictory_observations": contradictory,
        "missing_information": missing,
    }


def _evaluate_provenance_consistency(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    ev_a: Evidence,
    ev_b: Evidence,
    prov_a: Optional[Provenance],
    prov_b: Optional[Provenance],
    feat_a: Optional[ExtractedFeature],
    feat_b: Optional[ExtractedFeature],
) -> Dict[str, Any]:
    """Signal 4: Evaluate chain-of-custody, device, acquisition, and SHA-256 provenance consistency."""
    supporting: List[Dict[str, Any]] = []
    contradictory: List[Dict[str, Any]] = []
    missing: List[str] = []
    limitations: List[str] = []

    provenance_missing = prov_a is None or prov_b is None
    if prov_a is None:
        missing.append(f"Provenance record missing for evidence #{ev_a.id} ('{ev_a.original_filename}'); missing provenance is not tampering.")
    if prov_b is None:
        missing.append(f"Provenance record missing for evidence #{ev_b.id} ('{ev_b.original_filename}'); missing provenance is not tampering.")

    provenance_conflict = False
    for ev, prov in ((ev_a, prov_a), (ev_b, prov_b)):
        if prov is not None and (prov.integrity_status or "").strip().casefold() in _FAILED_INTEGRITY_STATES:
            provenance_conflict = True
            contradictory.append(
                {
                    "signal": "integrity_status_anomaly",
                    "evidence_id": ev.id,
                    "integrity_status": prov.integrity_status,
                    "detail": f"Evidence #{ev.id} records integrity_status='{prov.integrity_status}', requiring analyst inspection.",
                }
            )

    # Identical byte digest proves post-ingestion byte identity only
    if ev_a.id != ev_b.id and ev_a.sha256_hash and ev_a.sha256_hash == ev_b.sha256_hash:
        limitations.append(
            "Matching SHA-256 hash across evidence items proves post-ingestion byte identity only, not authenticity or independent corroboration."
        )
        supporting.append(
            {
                "signal": "matching_post_ingestion_sha256",
                "sha256_hash": ev_a.sha256_hash,
                "detail": "Both evidence files share identical post-ingestion SHA-256 digest.",
            }
        )
        if (
            ev_a.source_device
            and ev_b.source_device
            and ev_a.source_device.strip().casefold() != ev_b.source_device.strip().casefold()
        ):
            provenance_conflict = True
            contradictory.append(
                {
                    "signal": "identical_hash_conflicting_source_device",
                    "device_a": ev_a.source_device,
                    "device_b": ev_b.source_device,
                    "detail": (
                        f"Identical files claim conflicting source devices ('{ev_a.source_device}' vs '{ev_b.source_device}')."
                    ),
                }
            )

    # Check device mismatch between Evidence.source_device and EXIF camera metadata on the same artifact
    for ev, prov, feat in ((ev_a, prov_a, feat_a), (ev_b, prov_b, feat_b)):
        if ev.source_device and feat and isinstance(feat.extracted_features, dict):
            cam = feat.extracted_features.get("camera") or {}
            if isinstance(cam, dict):
                cam_make = str(cam.get("make") or "").strip().casefold()
                src_dev = ev.source_device.strip().casefold()
                # Flag clear explicit brand contradiction (e.g. provenance says Canon, EXIF says Nikon)
                known_brands = ("nikon", "canon", "sony", "apple", "samsung", "google", "fujifilm", "leica")
                src_brands = {b for b in known_brands if b in src_dev}
                cam_brands = {b for b in known_brands if b in cam_make}
                if src_brands and cam_brands and src_brands != cam_brands:
                    provenance_conflict = True
                    contradictory.append(
                        {
                            "signal": "source_device_vs_exif_conflict",
                            "evidence_id": ev.id,
                            "source_device": ev.source_device,
                            "exif_make": cam.get("make"),
                            "detail": (
                                f"Evidence #{ev.id} provenance source_device '{ev.source_device}' "
                                f"conflicts with EXIF make '{cam.get('make')}'."
                            ),
                        }
                    )

        if prov and prov.acquisition_method and ev.source_device:
            supporting.append(
                {
                    "signal": "custody_metadata_present",
                    "evidence_id": ev.id,
                    "acquisition_method": prov.acquisition_method,
                    "integrity_status": prov.integrity_status,
                }
            )

    if claim_a.evidence_id == claim_b.evidence_id and (
        claim_a.modality == "provenance" and claim_b.modality == "provenance"
    ):
        if (
            claim_a.predicate == claim_b.predicate
            and claim_a.object_value
            and claim_b.object_value
            and claim_a.object_value.strip().casefold() != claim_b.object_value.strip().casefold()
        ):
            provenance_conflict = True
            contradictory.append(
                {
                    "signal": "conflicting_provenance_claims",
                    "detail": f"Conflicting provenance claims on '{claim_a.predicate}'.",
                }
            )

    if any(c.modality == "image_metadata" for c in (claim_a, claim_b)):
        limitations.append("EXIF metadata alone is mutable and cannot establish authenticity.")

    return {
        "provenance_missing": provenance_missing,
        "provenance_conflict": provenance_conflict,
        "supporting_observations": supporting,
        "contradictory_observations": contradictory,
        "missing_information": missing,
        "limitations": limitations,
    }


def _evaluate_cross_modal_consistency(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    ev_a: Evidence,
    ev_b: Evidence,
    cand: Optional[RelationshipCandidate],
) -> Dict[str, Any]:
    """Signal 5: Preserve modality provenance and isolate retrieval similarity from proof."""
    is_cross_modal = (claim_a.modality != claim_b.modality) or (ev_a.file_type != ev_b.file_type)
    cand_signals = list(cand.retrieval_signals or []) if cand else []
    sim_scores = dict(cand.similarity_scores or {}) if cand else {}

    limitations: List[str] = []
    if "VISUAL_SIMILARITY" in cand_signals or "visual_cosine" in sim_scores:
        limitations.append(
            "CLIP visual similarity is treated strictly as retrieval evidence, never entity or event verification."
        )
    if "TEXT_SIMILARITY" in cand_signals or "text_cosine" in sim_scores:
        limitations.append(
            "MiniLM text similarity is treated strictly as geometric retrieval evidence, never entailment or relationship proof."
        )

    return {
        "is_cross_modal": is_cross_modal,
        "source_modality": claim_a.modality,
        "target_modality": claim_b.modality,
        "source_file_type": ev_a.file_type,
        "target_file_type": ev_b.file_type,
        "source_extraction_method": claim_a.extraction_method,
        "target_extraction_method": claim_b.extraction_method,
        "candidate_retrieval_signals": cand_signals,
        "candidate_similarity_scores_context": sim_scores,
        "limitations": limitations,
    }


def _decide_relationship_verification(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    ev_a: Evidence,
    ev_b: Evidence,
    cand: Optional[RelationshipCandidate],
    cfg: VerificationConfig,
    ent: Dict[str, Any],
    evt: Dict[str, Any],
    tmp: Dict[str, Any],
    prov: Dict[str, Any],
    xm: Dict[str, Any],
) -> Tuple[str, Optional[str], str, str, List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Conservative, deterministic verification decision engine returning:
    (decision_status, relationship_type, rationale, limitations_text, supporting, contradictory, missing)
    """
    supporting = list(ent["supporting_observations"]) + list(evt["supporting_observations"]) + list(tmp["supporting_observations"]) + list(prov["supporting_observations"])
    contradictory = list(ent["contradictory_observations"]) + list(evt["contradictory_observations"]) + list(tmp["contradictory_observations"]) + list(prov["contradictory_observations"])
    missing = list(dict.fromkeys(ent["missing_information"] + evt["missing_information"] + tmp["missing_information"] + prov["missing_information"]))

    limitation_notes: List[str] = list(dict.fromkeys(prov["limitations"] + xm["limitations"]))
    limitation_notes.append("A verified relationship does not prove that either underlying claim is factually true.")

    # Guard 1: Superseded claims must never become newly verified relationships unless explicitly handled
    if (claim_a.is_superseded or claim_b.is_superseded) and not cfg.include_superseded:
        contradictory.append(
            {
                "signal": "superseded_endpoint_claim",
                "claim_a_superseded": bool(claim_a.is_superseded),
                "claim_b_superseded": bool(claim_b.is_superseded),
                "detail": "One or both claims have been superseded by a newer extraction run.",
            }
        )
        return (
            "REQUIRES_REVIEW",
            None,
            "Verification withheld because one or both endpoint claims are marked superseded; re-evaluate active replacement claims.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    # Guard 2: Rejected endpoint claims cannot ground a verified relationship
    if claim_a.verification_status == "REJECTED" or claim_b.verification_status == "REJECTED":
        contradictory.append(
            {
                "signal": "rejected_endpoint_claim",
                "status_a": claim_a.verification_status,
                "status_b": claim_b.verification_status,
                "detail": "At least one endpoint claim carries analyst verification_status='REJECTED'.",
            }
        )
        return (
            "REJECTED",
            None,
            "Candidate rejected because an underlying claim has verification_status='REJECTED'.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    # Guard 3: Critical conflicts or DISPUTED claims -> REQUIRES_REVIEW
    if prov["provenance_conflict"]:
        return (
            "REQUIRES_REVIEW",
            None,
            "Contradictory provenance observations detected; analyst review required before establishing a relationship.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )
    if ent["entity_conflict"]:
        return (
            "REQUIRES_REVIEW",
            None,
            "Conflicting entity attributes detected between claims; analyst review required.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )
    if claim_a.verification_status == "DISPUTED" or claim_b.verification_status == "DISPUTED":
        return (
            "REQUIRES_REVIEW",
            None,
            "At least one claim is marked DISPUTED; analyst adjudication required.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )
    if evt["explicit_event_match"] and tmp["both_reliable"] and tmp["temporal_state"] == "NON_OVERLAPPING_SEPARATED":
        return (
            "REQUIRES_REVIEW",
            None,
            "Claims reference the same event_reference yet carry non-overlapping reliable timestamps; analyst review required.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    has_entity = bool(ent["shared_entities"])
    has_device = bool(ent["shared_devices"])
    has_event_match = bool(evt["explicit_event_match"])
    has_event_mismatch = bool(evt["explicit_event_mismatch"])
    sim_time = tmp["temporal_state"] == "COMPATIBLE_SIMULTANEOUS"
    sep_time = tmp["temporal_state"] == "NON_OVERLAPPING_SEPARATED"
    proposed = cfg.proposed_relationship_type

    # Guard 4: Explicit incompatibility rejections
    if proposed == "SAME_EVENT" and (has_event_mismatch or sep_time):
        return (
            "REJECTED",
            None,
            "Proposed SAME_EVENT rejected due to distinct event references or reliably separated non-overlapping timestamps.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    if has_event_mismatch and not has_entity and not has_device:
        return (
            "REJECTED",
            None,
            "Claims reference incompatible event contexts without shared entity or device identity.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    if sep_time and not tmp["strict_causal_order"] and not has_entity and not has_device:
        return (
            "REJECTED",
            None,
            "Reliable aligned/normalized timestamps do not overlap and no shared entity, device, or causal linkage supports a relationship.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    if evt["location_conflict"]:
        return (
            "REQUIRES_REVIEW",
            None,
            "Conflicting location attributes detected within compatible or unknown temporal/event context; analyst review required.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    # Unverified investigator-entered claims carry unauthenticated attribution and require analyst review before promotion
    either_manual_unverified = (
        (claim_a.claim_origin == "investigator_entered" and claim_a.verification_status == "UNVERIFIED")
        or (claim_b.claim_origin == "investigator_entered" and claim_b.verification_status == "UNVERIFIED")
    )

    # Evaluate relationship type deterministically from independent evidence
    verified_type: Optional[str] = None
    rationale = ""

    # 1. CAUSAL_SEQUENCE
    if (
        tmp["both_reliable"]
        and tmp["strict_causal_order"]
        and evt["causal_cue"]
        and not has_event_mismatch
        and (has_entity or has_device or has_event_match or ev_a.id == ev_b.id)
        and (proposed in (None, "CAUSAL_SEQUENCE"))
    ):
        verified_type = "CAUSAL_SEQUENCE"
        rationale = (
            f"Verified CAUSAL_SEQUENCE ({tmp['causal_direction']}, gap={tmp['edge_gap_seconds']}s within "
            f"±{tmp['combined_uncertainty_seconds']}s uncertainty) backed by shared entity/device context and explicit sequence cues."
        )

    # 2. SAME_DEVICE (preferred when claims assert device identity or share specific device across distinct evidence)
    elif (
        has_device
        and ev_a.id != ev_b.id
        and not has_event_match
        and (
            proposed == "SAME_DEVICE"
            or (
                proposed is None
                and (
                    claim_a.claim_type == "device_identity"
                    or claim_b.claim_type == "device_identity"
                    or (sep_time and not evt["causal_cue"])
                )
            )
        )
    ):
        verified_type = "SAME_DEVICE"
        rationale = (
            f"Verified SAME_DEVICE across evidence #{ev_a.id} and #{ev_b.id} via non-generic device identifier(s) "
            f"{ent['shared_devices']} with consistent provenance."
        )

    # 3. CROSS_MODAL_REFERENCE
    elif (
        xm["is_cross_modal"]
        and ev_a.id != ev_b.id
        and not has_event_mismatch
        and not sep_time
        and (has_event_match or ((has_entity or has_device) and (sim_time or not tmp["has_unreliable_timestamp"])))
        and (proposed in (None, "CROSS_MODAL_REFERENCE"))
        and not (claim_a.claim_type == "device_identity" and claim_b.claim_type == "device_identity")
    ):
        verified_type = "CROSS_MODAL_REFERENCE"
        rationale = (
            f"Verified CROSS_MODAL_REFERENCE linking '{claim_a.modality}' and '{claim_b.modality}' via independent "
            f"deterministic anchors ({'event_ref, ' if has_event_match else ''}{'entities=' + str(ent['shared_entities']) if has_entity else 'devices=' + str(ent['shared_devices'])})."
        )

    # 4. SAME_EVENT
    elif (
        not has_event_mismatch
        and not sep_time
        and (
            has_event_match
            or (sim_time and (has_entity or has_device or evt["location_match"]))
        )
        and (proposed in (None, "SAME_EVENT"))
    ):
        verified_type = "SAME_EVENT"
        rationale = (
            "Verified SAME_EVENT based on "
            + (
                f"explicit shared event_reference and compatible context"
                if has_event_match
                else f"compatible overlapping/close UTC intervals and shared entity/location anchors"
            )
            + "."
        )

    # 5. SAME_ENTITY
    elif (
        has_entity
        and (proposed in (None, "SAME_ENTITY"))
    ):
        verified_type = "SAME_ENTITY"
        event_note = " across distinct/unrelated events" if (has_event_mismatch or sep_time) else ""
        rationale = (
            f"Verified SAME_ENTITY via shared non-generic entity identifier(s) {ent['shared_entities']}{event_note}."
        )

    # Never promote a relationship anchored in an UNVERIFIED investigator-entered claim without analyst review
    if verified_type is not None and either_manual_unverified:
        limitation_notes.insert(
            0,
            "Candidate relies on an UNVERIFIED investigator-entered claim (self-reported attribution); manual analyst review required before promoting to EvidenceRelationship.",
        )
        return (
            "REQUIRES_REVIEW",
            None,
            f"Potential {verified_type} linkage depends on unverified manual claim(s); requires explicit analyst review.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    if verified_type is not None:
        return (
            "VERIFIED",
            verified_type,
            rationale,
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    # Explicit rejection when similar wording + incompatible event/time exists without entity match
    if evt["lexical_similarity_only"] and (sep_time or has_event_mismatch or evt["location_conflict"]):
        return (
            "REJECTED",
            None,
            "Claims exhibit wording similarity but describe incompatible events/times/locations with no shared identity.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    if sep_time and not has_entity and not has_device:
        return (
            "REJECTED",
            None,
            "Reliable aligned/normalized timestamps do not overlap and no independent entity/device anchor supports linking these claims.",
            " ".join(limitation_notes),
            supporting,
            contradictory,
            missing,
        )

    # Conservative fallback: INSUFFICIENT_INFORMATION (covers CLIP/MiniLM-only, unknown timezone, generic tokens, missing anchors)
    return (
        "INSUFFICIENT_INFORMATION",
        None,
        "Available deterministic observations do not provide sufficient independent evidence to verify or reject a relationship.",
        " ".join(limitation_notes),
        supporting,
        contradictory,
        missing,
    )


def _compute_signal_coverage_ratio(
    ent: Dict[str, Any],
    evt: Dict[str, Any],
    tmp: Dict[str, Any],
    prov: Dict[str, Any],
) -> float:
    """Deterministic structural coverage ratio (verified_dimensions / 4), NOT a calibrated probability."""
    hits = 0
    if ent["shared_entities"] or ent["shared_devices"]:
        hits += 1
    if evt["explicit_event_match"] or evt["location_match"] or evt["causal_cue"]:
        hits += 1
    if tmp["both_reliable"] and tmp["temporal_state"] in ("COMPATIBLE_SIMULTANEOUS", "NON_OVERLAPPING_SEPARATED"):
        hits += 1
    if not prov["provenance_missing"] and not prov["provenance_conflict"]:
        hits += 1
    return round(max(0.25, min(1.0, hits / 4.0)), 4)


def verify_case_relationships(
    db: Session,
    case_id: int,
    candidate_ids: Optional[List[int]] = None,
    config: Optional[VerificationConfig] = None,
) -> Dict[str, Any]:
    """Deterministically verify RelationshipCandidate records scoped strictly to case_id."""
    _validate_case_exists(db, case_id)
    cfg = config or VerificationConfig()
    if cfg.proposed_relationship_type is not None and cfg.proposed_relationship_type not in RELATIONSHIP_TYPES:
        raise ValueError(
            f"Invalid proposed_relationship_type '{cfg.proposed_relationship_type}'. Allowed: {RELATIONSHIP_TYPES}"
        )

    q_cand = db.query(RelationshipCandidate).filter(RelationshipCandidate.case_id == case_id)
    if candidate_ids is not None:
        if not candidate_ids:
            return {
                "case_id": case_id,
                "evaluated_candidates_count": 0,
                "verified_count": 0,
                "rejected_count": 0,
                "requires_review_count": 0,
                "insufficient_information_count": 0,
                "preserved_existing_decisions": 0,
                "preserved_analyst_decisions": 0,
                "newly_created_relationships": 0,
                "verification_method": VERIFICATION_METHOD,
                "verification_version": VERIFICATION_VERSION,
                "verifications": [],
            }
        unique_cand_ids = list(dict.fromkeys(candidate_ids))
        candidates = (
            q_cand.filter(RelationshipCandidate.id.in_(unique_cand_ids))
            .order_by(RelationshipCandidate.id.asc())
            .all()
        )
        if len(candidates) != len(unique_cand_ids):
            raise LookupError(
                f"One or more requested candidate IDs were not found in Case ID {case_id}."
            )
    else:
        candidates = (
            q_cand.order_by(
                RelationshipCandidate.priority_score.desc(),
                RelationshipCandidate.canonical_claim_a_id.asc(),
                RelationshipCandidate.canonical_claim_b_id.asc(),
                RelationshipCandidate.id.asc(),
            ).all()
        )

    if not candidates:
        return {
            "case_id": case_id,
            "evaluated_candidates_count": 0,
            "verified_count": 0,
            "rejected_count": 0,
            "requires_review_count": 0,
            "insufficient_information_count": 0,
            "preserved_existing_decisions": 0,
            "preserved_analyst_decisions": 0,
            "newly_created_relationships": 0,
            "verification_method": VERIFICATION_METHOD,
            "verification_version": VERIFICATION_VERSION,
            "verifications": [],
        }

    # Bulk-load case-scoped supporting records once
    claim_ids = sorted({c_id for cand in candidates for c_id in (cand.canonical_claim_a_id, cand.canonical_claim_b_id)})
    claims_by_id = {
        c.id: c
        for c in db.query(EvidenceClaim)
        .filter(EvidenceClaim.case_id == case_id, EvidenceClaim.id.in_(claim_ids))
        .all()
    }
    ev_ids = sorted({c.evidence_id for c in claims_by_id.values()})
    ev_by_id = {
        e.id: e
        for e in db.query(Evidence)
        .filter(Evidence.case_id == case_id, Evidence.id.in_(ev_ids))
        .all()
    }
    prov_by_ev = {
        p.evidence_id: p
        for p in db.query(Provenance).filter(Provenance.evidence_id.in_(ev_ids)).all()
    }
    feat_by_ev = {
        f.evidence_id: f
        for f in db.query(ExtractedFeature).filter(ExtractedFeature.evidence_id.in_(ev_ids)).all()
    }
    obs_ids = sorted({c.temporal_observation_id for c in claims_by_id.values() if c.temporal_observation_id is not None})
    obs_by_id = (
        {
            o.id: o
            for o in db.query(TemporalObservation)
            .filter(TemporalObservation.case_id == case_id, TemporalObservation.id.in_(obs_ids))
            .all()
        }
        if obs_ids
        else {}
    )

    existing_current_vers = {
        (v.canonical_claim_a_id, v.canonical_claim_b_id): v
        for v in db.query(RelationshipVerification)
        .filter(RelationshipVerification.case_id == case_id, RelationshipVerification.is_current.is_(True))
        .all()
    }
    existing_rels_by_pair: Dict[Tuple[int, int], EvidenceRelationship] = {}
    for rel in db.query(EvidenceRelationship).filter(EvidenceRelationship.case_id == case_id).all():
        existing_rels_by_pair[(rel.canonical_claim_a_id, rel.canonical_claim_b_id)] = rel

    counts = {
        "VERIFIED": 0,
        "REJECTED": 0,
        "REQUIRES_REVIEW": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }
    preserved_existing = 0
    preserved_analyst = 0
    newly_created_rels = 0
    results: List[RelationshipVerification] = []
    now_ts = datetime.now(timezone.utc)

    try:
        for cand in candidates:
            if cand.case_id != case_id:
                raise RuntimeError(f"Cross-case candidate {cand.id} blocked (case={cand.case_id} != {case_id}).")

            pair_key = (cand.canonical_claim_a_id, cand.canonical_claim_b_id)
            claim_a = claims_by_id.get(cand.canonical_claim_a_id)
            claim_b = claims_by_id.get(cand.canonical_claim_b_id)
            if not claim_a or not claim_b:
                raise RuntimeError(f"Claims for candidate {cand.id} missing in case {case_id}.")

            ev_a = ev_by_id[claim_a.evidence_id]
            ev_b = ev_by_id[claim_b.evidence_id]
            existing_ver = existing_current_vers.get(pair_key)
            existing_rel = existing_rels_by_pair.get(pair_key)

            # Respect analyst decisions strictly: DISMISSED candidate or CONFIRMED/REJECTED EvidenceRelationship
            if cand.candidate_status == "DISMISSED" or (
                existing_rel is not None and existing_rel.review_status in ("CONFIRMED", "REJECTED")
            ):
                preserved_analyst += 1
                if existing_ver is not None:
                    existing_ver.analyst_decision_preserved = True
                    counts[existing_ver.decision_status] += 1
                    results.append(existing_ver)
                else:
                    preserved_ver = RelationshipVerification(
                        case_id=case_id,
                        candidate_id=cand.id,
                        relationship_id=existing_rel.id if existing_rel else None,
                        source_claim_id=pair_key[0],
                        target_claim_id=pair_key[1],
                        canonical_claim_a_id=pair_key[0],
                        canonical_claim_b_id=pair_key[1],
                        evidence_a_id=ev_a.id,
                        evidence_b_id=ev_b.id,
                        decision_status=(
                            "VERIFIED"
                            if (existing_rel and existing_rel.review_status == "CONFIRMED")
                            else "REJECTED"
                        ),
                        relationship_type=(
                            existing_rel.relationship_type
                            if (existing_rel and existing_rel.review_status == "CONFIRMED")
                            else None
                        ),
                        proposed_relationship_type=cfg.proposed_relationship_type,
                        verification_signals={"analyst_preserved": True},
                        supporting_observations=[],
                        contradictory_observations=[],
                        missing_information=[],
                        decision_rationale="Existing analyst decision preserved without automated override.",
                        uncertainty_and_limitations="Analyst decision preserved verbatim.",
                        verification_method=VERIFICATION_METHOD,
                        verification_version=VERIFICATION_VERSION,
                        is_current=True,
                        analyst_decision_preserved=True,
                        decided_at=now_ts,
                    )
                    db.add(preserved_ver)
                    db.flush()
                    existing_current_vers[pair_key] = preserved_ver
                    counts[preserved_ver.decision_status] += 1
                    results.append(preserved_ver)
                continue

            # Independent multi-signal evaluation (never trusting 2E.2.1 signals blindly)
            ent_sig = _evaluate_entity_consistency(
                claim_a, claim_b, ev_a, ev_b, feat_by_ev.get(ev_a.id), feat_by_ev.get(ev_b.id)
            )
            evt_sig = _evaluate_event_consistency(claim_a, claim_b)
            tmp_sig = _evaluate_temporal_consistency(
                claim_a,
                claim_b,
                obs_by_id.get(claim_a.temporal_observation_id) if claim_a.temporal_observation_id else None,
                obs_by_id.get(claim_b.temporal_observation_id) if claim_b.temporal_observation_id else None,
                cfg,
            )
            prov_sig = _evaluate_provenance_consistency(
                claim_a,
                claim_b,
                ev_a,
                ev_b,
                prov_by_ev.get(ev_a.id),
                prov_by_ev.get(ev_b.id),
                feat_by_ev.get(ev_a.id),
                feat_by_ev.get(ev_b.id),
            )
            xm_sig = _evaluate_cross_modal_consistency(claim_a, claim_b, ev_a, ev_b, cand)

            decision_status, rel_type, rationale, limitations_text, supporting, contradictory, missing = (
                _decide_relationship_verification(
                    claim_a=claim_a,
                    claim_b=claim_b,
                    ev_a=ev_a,
                    ev_b=ev_b,
                    cand=cand,
                    cfg=cfg,
                    ent=ent_sig,
                    evt=evt_sig,
                    tmp=tmp_sig,
                    prov=prov_sig,
                    xm=xm_sig,
                )
            )

            all_signals = {
                "entity": ent_sig,
                "event": evt_sig,
                "temporal": tmp_sig,
                "provenance": prov_sig,
                "cross_modal": xm_sig,
            }

            # Check idempotency against current verification record for this pair
            if (
                existing_ver is not None
                and existing_ver.decision_status == decision_status
                and existing_ver.relationship_type == rel_type
                and existing_ver.proposed_relationship_type == cfg.proposed_relationship_type
                and existing_ver.verification_signals == all_signals
                and existing_ver.verification_version == VERIFICATION_VERSION
            ):
                preserved_existing += 1
                counts[decision_status] += 1
                results.append(existing_ver)
                continue

            linked_rel_id: Optional[int] = None
            if decision_status == "VERIFIED" and rel_type is not None:
                if existing_rel is not None:
                    linked_rel_id = existing_rel.id
                else:
                    coverage_ratio = _compute_signal_coverage_ratio(ent_sig, evt_sig, tmp_sig, prov_sig)
                    new_rel = EvidenceRelationship(
                        case_id=case_id,
                        source_claim_id=pair_key[0],
                        target_claim_id=pair_key[1],
                        canonical_claim_a_id=pair_key[0],
                        canonical_claim_b_id=pair_key[1],
                        evidence_a_id=ev_a.id,
                        evidence_b_id=ev_b.id,
                        relationship_type=rel_type,
                        link_status="RELATED",
                        matching_rationale=rationale,
                        supporting_signals={
                            "candidate_id": cand.id,
                            "verification_method": VERIFICATION_METHOD,
                            "verification_version": VERIFICATION_VERSION,
                            "confidence_meaning": "deterministic_signal_coverage_ratio_not_probability",
                            "verification_signals": all_signals,
                            "supporting_observations": supporting,
                            "missing_information": missing,
                            "uncertainty_and_limitations": limitations_text,
                        },
                        relationship_confidence=coverage_ratio,
                        review_status="UNREVIEWED",
                    )
                    db.add(new_rel)
                    db.flush()
                    existing_rels_by_pair[pair_key] = new_rel
                    linked_rel_id = new_rel.id
                    newly_created_rels += 1

                if cand.candidate_status == "PENDING_SCREENING":
                    cand.candidate_status = "PROMOTED_TO_RELATIONSHIP"

            if existing_ver is not None:
                existing_ver.is_current = False
                db.flush()

            new_ver = RelationshipVerification(
                case_id=case_id,
                candidate_id=cand.id,
                relationship_id=linked_rel_id,
                source_claim_id=pair_key[0],
                target_claim_id=pair_key[1],
                canonical_claim_a_id=pair_key[0],
                canonical_claim_b_id=pair_key[1],
                evidence_a_id=ev_a.id,
                evidence_b_id=ev_b.id,
                decision_status=decision_status,
                relationship_type=rel_type,
                proposed_relationship_type=cfg.proposed_relationship_type,
                verification_signals=all_signals,
                supporting_observations=supporting,
                contradictory_observations=contradictory,
                missing_information=missing,
                decision_rationale=rationale,
                uncertainty_and_limitations=limitations_text,
                verification_method=VERIFICATION_METHOD,
                verification_version=VERIFICATION_VERSION,
                is_current=True,
                superseded_by_verification_id=None,
                analyst_decision_preserved=False,
                decided_at=now_ts,
            )
            db.add(new_ver)
            db.flush()
            if existing_ver is not None:
                existing_ver.superseded_by_verification_id = new_ver.id
                db.flush()

            existing_current_vers[pair_key] = new_ver
            counts[decision_status] += 1
            results.append(new_ver)

        db.commit()
        for v in results:
            db.refresh(v)
    except Exception:
        db.rollback()
        raise

    return {
        "case_id": case_id,
        "evaluated_candidates_count": len(candidates),
        "verified_count": counts["VERIFIED"],
        "rejected_count": counts["REJECTED"],
        "requires_review_count": counts["REQUIRES_REVIEW"],
        "insufficient_information_count": counts["INSUFFICIENT_INFORMATION"],
        "preserved_existing_decisions": preserved_existing,
        "preserved_analyst_decisions": preserved_analyst,
        "newly_created_relationships": newly_created_rels,
        "verification_method": VERIFICATION_METHOD,
        "verification_version": VERIFICATION_VERSION,
        "verifications": results,
    }


def list_relationship_verifications(
    db: Session,
    case_id: int,
    decision_status: Optional[str] = None,
    relationship_type: Optional[str] = None,
    include_history: bool = False,
    skip: int = 0,
    limit: int = 50,
) -> Dict[str, Any]:
    """List case-isolated RelationshipVerification decisions with optional history and filters."""
    _validate_case_exists(db, case_id)
    if decision_status is not None and decision_status not in VERIFICATION_DECISION_STATUSES:
        raise ValueError(
            f"Invalid decision_status '{decision_status}'. Allowed: {VERIFICATION_DECISION_STATUSES}"
        )
    if relationship_type is not None and relationship_type not in RELATIONSHIP_TYPES:
        raise ValueError(
            f"Invalid relationship_type '{relationship_type}'. Allowed: {RELATIONSHIP_TYPES}"
        )

    q = db.query(RelationshipVerification).filter(RelationshipVerification.case_id == case_id)
    if not include_history:
        q = q.filter(RelationshipVerification.is_current.is_(True))
    if decision_status:
        q = q.filter(RelationshipVerification.decision_status == decision_status)
    if relationship_type:
        q = q.filter(RelationshipVerification.relationship_type == relationship_type)

    total = q.count()
    items = (
        q.order_by(
            RelationshipVerification.decided_at.desc(),
            RelationshipVerification.canonical_claim_a_id.asc(),
            RelationshipVerification.canonical_claim_b_id.asc(),
            RelationshipVerification.id.desc(),
        )
        .offset(skip)
        .limit(limit)
        .all()
    )
    return {
        "case_id": case_id,
        "total": total,
        "skip": skip,
        "limit": limit,
        "items": items,
    }


def get_case_relationship_detail(
    db: Session,
    case_id: int,
    relationship_id: int,
) -> Tuple[EvidenceRelationship, Optional[RelationshipVerification]]:
    """Fetch a verified EvidenceRelationship strictly within case_id alongside its verification record."""
    _validate_case_exists(db, case_id)
    rel = (
        db.query(EvidenceRelationship)
        .filter(EvidenceRelationship.id == relationship_id, EvidenceRelationship.case_id == case_id)
        .first()
    )
    if not rel:
        raise LookupError(f"EvidenceRelationship ID {relationship_id} not found in Case ID {case_id}.")

    ver = (
        db.query(RelationshipVerification)
        .filter(
            RelationshipVerification.case_id == case_id,
            RelationshipVerification.relationship_id == rel.id,
            RelationshipVerification.is_current.is_(True),
        )
        .first()
    )
    return rel, ver
