"""Case-isolated deterministic cross-modal conflict detection engine (Milestone 2E.2.3).

Evaluates verified EvidenceRelationship records (and isolated single-source claim gaps)
strictly within a single investigation case to surface factual, temporal, provenance, and
cross-modal incompatibilities without mutating underlying Evidence, Provenance,
TemporalObservation, EvidenceClaim, or EvidenceRelationship records.

Design guardrails:
- Purely deterministic rules (no NLI models, no LLMs, no uncalibrated probabilities).
- Never infers which claim is true, never asserts tampering/guilt, never propagates
  conflict into automated truth rejection or automated relationship tampering.
- Distinguishes decision_state (DETECTED, REQUIRES_REVIEW, SUPPRESSED,
  INSUFFICIENT_INFORMATION) independently from severity (CRITICAL, HIGH, MEDIUM, LOW, INFO).
- Suppresses weak, unaligned, missing, uncertain, conditional, hypothetical,
  unverified-manual, low-confidence OCR/ASR, CLIP/MiniLM-only, and benign-transform cases
  with explicit, auditable suppression_reasons.
- Preserves existing human analyst review decisions (ACCEPTED/REJECTED/DEFERRED) and
  maintains versioned history across detector upgrades.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid
from sqlalchemy import case as sql_case, func
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.conflict import (
    ASSESSMENT_STATUSES,
    CONFLICT_CATEGORIES,
    CONFLICT_DECISION_STATES,
    CONFLICT_SEVERITIES,
    ConflictAssessment,
    EvidenceClaim,
    EvidenceRelationship,
    RelationshipCandidate,
    RelationshipVerification,
)
from app.models.evidence import Evidence
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.extracted_feature import ExtractedFeature
from app.models.processing_log import ProcessingLog
from app.models.provenance import Provenance
from app.models.temporal import TemporalObservation
from app.services.temporal.timezone_normalizer import as_utc

logger = logging.getLogger(__name__)

DETECTION_METHOD = "deterministic_cross_modal_conflict_engine"
DEFAULT_DETECTOR_VERSION = "conflict_detector_v1.0.0"

_UNRELIABLE_TIMEZONE_STATUSES = frozenset(
    {"UNKNOWN", "AMBIGUOUS_LOCAL", "NONEXISTENT_LOCAL", "INVALID"}
)
_SUPPRESSED_ALIGNMENT_STATUSES = frozenset(
    {
        "INSUFFICIENT_ANCHORS",
        "TIMEZONE_UNKNOWN",
        "INVALID_TIMESTAMP",
        "REVIEW_REQUIRED",
        "CONFLICTING_ANCHORS",
        "UNRELIABLE",
    }
)
_PRECISION_HALF_WIDTH_SECONDS: Dict[str, float] = {
    "YEAR": 183 * 86400.0,
    "YEAR_ONLY": 183 * 86400.0,
    "MONTH": 15 * 86400.0,
    "MONTH_ONLY": 15 * 86400.0,
    "DAY": 12 * 3600.0,
    "DATE_ONLY": 12 * 3600.0,
    "HOUR": 1800.0,
    "HOUR_ONLY": 1800.0,
    "MINUTE": 30.0,
    "MINUTE_ONLY": 30.0,
    "SECOND": 0.5,
    "MILLISECOND": 0.005,
    "MICROSECOND": 0.0005,
}
_CAPTURE_OR_EVENT_TIMESTAMP_TYPES = frozenset(
    {
        "EXIF_CAPTURE",
        "EXIF_DATETIME_ORIGINAL",
        "SYSTEM_LOG",
        "LOG_TIMESTAMP",
        "EVENT_TIME",
        "AUDIO_CAPTURE",
        "VIDEO_CAPTURE",
        "GPS_FIX",
        "GPS_TIME",
        "FILE_CREATED",
        "CREATED",
        "DOCUMENT_DATE",
        "OCR_DATE",
    }
)
_FILESYSTEM_OR_MODIFICATION_TIMESTAMP_TYPES = frozenset(
    {
        "FILE_MODIFIED",
        "FILE_ACCESSED",
        "FILESYSTEM_MTIME",
        "FILESYSTEM_ATIME",
        "FILESYSTEM_CTIME",
        "UPLOAD_TIME",
        "INGESTION_TIME",
        "EXIF_MODIFY_DATE",
    }
)

_UNCERTAIN_OR_CONDITIONAL_RE = re.compile(
    r"\b(if|unless|assuming|provided that|in case|contingent upon|hypothetically|suppose|"
    r"might|may|could|possibly|perhaps|allegedly|unconfirmed|suspected|reportedly|"
    r"speculative|uncertain)\b",
    re.IGNORECASE,
)

_CANONICAL_PREDICATES: Dict[str, str] = {
    "location": "location",
    "located_at": "location",
    "present_at": "location",
    "observed_at": "location",
    "observed_in": "location",
    "place": "location",
    "position": "location",
    "status": "state",
    "state": "state",
    "lock_state": "state",
    "door_state": "state",
    "door_status": "state",
    "access_result": "access_status",
    "access_status": "access_status",
    "access_granted": "access_status",
    "entry_status": "access_status",
    "device": "device_id",
    "device_id": "device_id",
    "source_device": "device_id",
    "camera_id": "device_id",
    "identity": "identity",
    "person": "identity",
    "actor": "identity",
    "badge_id": "badge_id",
    "count": "count",
    "presence": "presence",
    "action": "action",
}

_MUTEX_PREDICATES = frozenset(
    {"location", "state", "access_status", "device_id", "identity", "badge_id", "count", "presence"}
)

_ANTONYM_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("locked", "unlocked"),
    ("open", "closed"),
    ("present", "absent"),
    ("granted", "denied"),
    ("allowed", "denied"),
    ("authorized", "unauthorized"),
    ("valid", "invalid"),
    ("true", "false"),
    ("yes", "no"),
    ("inside", "outside"),
    ("entered", "exited"),
    ("on", "off"),
    ("active", "inactive"),
    ("alive", "dead"),
    ("connected", "disconnected"),
)
_ANTONYM_LOOKUP: Dict[str, Set[str]] = {}
for _a, _b in _ANTONYM_PAIRS:
    _ANTONYM_LOOKUP.setdefault(_a, set()).add(_b)
    _ANTONYM_LOOKUP.setdefault(_b, set()).add(_a)

_VALUE_SYNONYMS: Dict[str, str] = {
    "rm": "room",
    "bldg": "building",
    "blk": "block",
    "flr": "floor",
    "unauthorized": "denied",
    "rejected": "denied",
    "permitted": "granted",
    "allowed": "granted",
    "admitted": "granted",
    "locked_shut": "locked",
    "secured": "locked",
    "unsecured": "unlocked",
}

_BENIGN_TRANSFORMS = frozenset(
    {
        "exif_orientation",
        "orientation_normalization",
        "thumbnail_generation",
        "decode_to_rgb",
        "lossless_decode",
        "lossless_transcode",
        "container_remux",
        "pdf_text_extraction",
        "ocr_preprocessing",
        "audio_resample",
        "format_normalization",
        "metadata_normalization",
        "sha256_ingest_hash",
    }
)

_ANALYST_PRESERVED_STATUSES = frozenset({"ACCEPTED", "REJECTED", "DEFERRED", "INCONCLUSIVE"})


@dataclass(frozen=True)
class ConflictDetectionConfig:
    """Explicit deterministic parameters for conflict detection."""

    detector_version: str = DEFAULT_DETECTOR_VERSION
    include_corroboration_checks: bool = True
    ocr_confidence_threshold: float = 0.60
    temporal_margin_seconds: float = 0.0
    max_history_entries: int = 50


@dataclass
class CaseConflictContext:
    """Preloaded case-scoped forensic records for conflict evaluators."""

    case_id: int
    claims_by_id: Dict[int, EvidenceClaim]
    evidence_by_id: Dict[int, Evidence]
    provenance_by_ev_id: Dict[int, Provenance]
    features_by_ev_id: Dict[int, ExtractedFeature]
    logs_by_ev_id: Dict[int, List[ProcessingLog]]
    obs_by_id: Dict[int, TemporalObservation]
    latest_ver_by_rel_id: Dict[int, RelationshipVerification]
    all_relationships: List[EvidenceRelationship]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm_str(value: Optional[str]) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[\s_\-]+", " ", value.strip().lower())
    cleaned = re.sub(r"[^\w\s]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _norm_tokens(value: Optional[str]) -> Set[str]:
    norm = _norm_str(value)
    if not norm:
        return set()
    return {_VALUE_SYNONYMS.get(tok, tok) for tok in norm.split() if tok}


def _norm_value_phrase(value: Optional[str]) -> str:
    norm = _norm_str(value)
    if not norm:
        return ""
    return " ".join(_VALUE_SYNONYMS.get(tok, tok) for tok in norm.split())


def _canonical_predicate(predicate: Optional[str]) -> str:
    norm = _norm_str(predicate).replace(" ", "_")
    return _CANONICAL_PREDICATES.get(norm, norm)


def _is_manual_unverified(claim: EvidenceClaim) -> bool:
    return (
        claim.claim_origin == "investigator_entered"
        and claim.verification_status == "UNVERIFIED"
    )


def _is_uncertain_or_conditional(claim: EvidenceClaim) -> bool:
    if claim.polarity == "uncertain":
        return True
    if claim.claim_text and _UNCERTAIN_OR_CONDITIONAL_RE.search(claim.claim_text):
        return True
    if claim.object_value and _UNCERTAIN_OR_CONDITIONAL_RE.search(claim.object_value):
        return True
    return False


def _claim_entities(claim: EvidenceClaim) -> Set[str]:
    out: Set[str] = set()
    if claim.subject:
        s = _norm_value_phrase(claim.subject)
        if s:
            out.add(s)
    for item in claim.entities_json or []:
        val = item.get("value") if isinstance(item, dict) else item
        s = _norm_value_phrase(str(val)) if val is not None else ""
        if s:
            out.add(s)
    return out


def _subjects_compatible(claim_a: EvidenceClaim, claim_b: EvidenceClaim) -> bool:
    subj_a = _norm_value_phrase(claim_a.subject)
    subj_b = _norm_value_phrase(claim_b.subject)
    if subj_a and subj_b:
        if subj_a == subj_b:
            return True
        if subj_a in subj_b or subj_b in subj_a:
            return True
        # Check cross-entity aliases recorded in entities_json
        ents_a = _claim_entities(claim_a)
        ents_b = _claim_entities(claim_b)
        if subj_a in ents_b or subj_b in ents_a:
            return True
        return False
    # If one omits subject, require overlapping non-empty entities
    ents_a = _claim_entities(claim_a)
    ents_b = _claim_entities(claim_b)
    if ents_a and ents_b:
        return bool(ents_a & ents_b)
    return False


def _is_ocr_or_asr(claim: EvidenceClaim) -> bool:
    haystack = " ".join(
        part.lower()
        for part in (
            claim.claim_type or "",
            claim.source_field or "",
            claim.extraction_method or "",
            str((claim.source_location or {}).get("channel", "")),
        )
        if part
    )
    return any(tok in haystack for tok in ("ocr", "asr", "transcript", "visual_text"))


def _timestamp_type_class(ts_type: Optional[str]) -> str:
    upper = (ts_type or "").strip().upper()
    if upper in _CAPTURE_OR_EVENT_TIMESTAMP_TYPES:
        return "EVENT_CAPTURE"
    if upper in _FILESYSTEM_OR_MODIFICATION_TIMESTAMP_TYPES:
        return "FILESYSTEM_MOD"
    if not upper or upper == "UNKNOWN":
        return "UNKNOWN"
    return upper


def _extract_temporal_bounds(
    claim: EvidenceClaim,
    ctx: CaseConflictContext,
) -> Dict[str, Any]:
    """Extract comparable raw/aligned timestamp interval and explicit reliability flags."""
    obs = ctx.obs_by_id.get(claim.temporal_observation_id) if claim.temporal_observation_id else None
    ev = ctx.evidence_by_id.get(claim.evidence_id)

    if obs is not None:
        raw_dt = as_utc(obs.timestamp_utc)
        aligned_dt = as_utc(obs.aligned_timestamp_utc)
        tz_status = (obs.timezone_status or "UNKNOWN").upper()
        align_status = (obs.alignment_status or "UNPROCESSED").upper()
        precision = (obs.timestamp_precision or "SECOND").upper()
        uncertainty = (
            float(obs.uncertainty_seconds)
            if obs.uncertainty_seconds is not None
            else (
                float(claim.temporal_uncertainty_seconds)
                if claim.temporal_uncertainty_seconds is not None
                else _PRECISION_HALF_WIDTH_SECONDS.get(precision, 0.5)
            )
        )
        effective_dt = aligned_dt if aligned_dt is not None else raw_dt
        return {
            "has_temporal": effective_dt is not None or bool(obs.timestamp_raw),
            "observation_id": obs.id,
            "timestamp_raw": obs.timestamp_raw,
            "timestamp_type": obs.timestamp_type,
            "timestamp_class": _timestamp_type_class(obs.timestamp_type),
            "timezone_status": tz_status,
            "alignment_status": align_status,
            "timestamp_precision": precision,
            "raw_utc": raw_dt.isoformat() if raw_dt else None,
            "aligned_utc": aligned_dt.isoformat() if aligned_dt else None,
            "clock_offset_seconds": obs.clock_offset_seconds,
            "start_dt": effective_dt,
            "end_dt": as_utc(claim.temporal_end_utc) or effective_dt,
            "uncertainty_seconds": uncertainty,
            "source_device": (ev.source_device if ev else None) or obs.source_identifier,
        }

    start_dt = as_utc(claim.temporal_start_utc)
    end_dt = as_utc(claim.temporal_end_utc) or start_dt
    uncertainty = (
        float(claim.temporal_uncertainty_seconds)
        if claim.temporal_uncertainty_seconds is not None
        else 0.5
    )
    return {
        "has_temporal": start_dt is not None,
        "observation_id": None,
        "timestamp_raw": start_dt.isoformat() if start_dt else None,
        "timestamp_type": claim.source_field,
        "timestamp_class": "CLAIM_TIMESTAMP",
        "timezone_status": "EXPLICIT" if start_dt is not None else "UNKNOWN",
        "alignment_status": "CLAIM_LEVEL",
        "timestamp_precision": "SECOND",
        "raw_utc": start_dt.isoformat() if start_dt else None,
        "aligned_utc": None,
        "clock_offset_seconds": None,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "uncertainty_seconds": uncertainty,
        "source_device": ev.source_device if ev else None,
    }


def _make_finding(
    *,
    conflict_category: str,
    decision_state: str,
    severity: str,
    detection_rule: str,
    supporting_claim_ids: List[int],
    contradicting_claim_ids: List[int],
    involved_evidence_ids: List[int],
    involved_claim_ids: List[int],
    relationship_id: Optional[int],
    observed_values: Dict[str, Any],
    expected_conditions: Dict[str, Any],
    supporting_observations: List[Dict[str, Any]],
    contradicting_observations: List[Dict[str, Any]],
    suppression_reasons: List[str],
    uncertainty_and_limitations: str,
    human_review_required: bool,
    temporal_delta_seconds: Optional[float] = None,
    combined_uncertainty_seconds: Optional[float] = None,
    semantic_contradiction_score: Optional[float] = None,
    retrieval_similarity_score: Optional[float] = None,
    reasoning_trace: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if conflict_category == "INSUFFICIENT_CORROBORATION":
        is_conflict = False
        assessment_status = "SUPPRESSED_INSUFFICIENT_CONTEXT"
    elif decision_state in ("SUPPRESSED", "INSUFFICIENT_INFORMATION"):
        is_conflict = False
        assessment_status = "SUPPRESSED_INSUFFICIENT_CONTEXT"
    else:
        is_conflict = True
        assessment_status = "OPEN"

    return {
        "conflict_category": conflict_category,
        "decision_state": decision_state,
        "is_conflict": is_conflict,
        "severity": severity,
        "assessment_status": assessment_status,
        "detection_rule": detection_rule,
        "supporting_claim_ids": sorted(set(supporting_claim_ids)),
        "contradicting_claim_ids": sorted(set(contradicting_claim_ids)),
        "involved_evidence_ids": sorted(set(involved_evidence_ids)),
        "involved_claim_ids": sorted(set(involved_claim_ids)),
        "relationship_id": relationship_id,
        "observed_values": observed_values,
        "expected_conditions": expected_conditions,
        "supporting_observations": supporting_observations,
        "contradicting_observations": contradicting_observations,
        "suppression_reasons": list(dict.fromkeys(suppression_reasons)),
        "uncertainty_and_limitations": uncertainty_and_limitations,
        "human_review_required": human_review_required,
        "temporal_delta_seconds": temporal_delta_seconds,
        "combined_uncertainty_seconds": combined_uncertainty_seconds,
        "semantic_contradiction_score": semantic_contradiction_score,
        "retrieval_similarity_score": retrieval_similarity_score,
        "reasoning_trace": reasoning_trace or {"rule": detection_rule},
    }


def _shared_event_context(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    rel: EvidenceRelationship,
) -> Tuple[bool, Optional[str]]:
    ev_a = _norm_value_phrase(claim_a.event_reference)
    ev_b = _norm_value_phrase(claim_b.event_reference)
    if ev_a and ev_b:
        if ev_a == ev_b:
            return True, f"event_reference:{ev_a}"
        return False, None
    if rel.relationship_type == "SAME_EVENT":
        return True, "relationship:SAME_EVENT"
    return False, None


# ---------------------------------------------------------------------------
# Modular Evaluator 1: Temporal Conflict Detector
# ---------------------------------------------------------------------------

def temporal_conflict_detector(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    rel: EvidenceRelationship,
    ctx: CaseConflictContext,
    config: ConflictDetectionConfig,
) -> Optional[Dict[str, Any]]:
    """Detect or suppress deterministic temporal incompatibilities on verified relationships."""
    ta = _extract_temporal_bounds(claim_a, ctx)
    tb = _extract_temporal_bounds(claim_b, ctx)

    if not ta["has_temporal"] and not tb["has_temporal"]:
        return None

    claim_ids = [claim_a.id, claim_b.id]
    ev_ids = [claim_a.evidence_id, claim_b.evidence_id]

    if not ta["has_temporal"] or not tb["has_temporal"]:
        return _make_finding(
            conflict_category="TEMPORAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="temporal_missing_peer_timestamp",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"claim_a": {k: v for k, v in ta.items() if k not in ("start_dt", "end_dt")},
                             "claim_b": {k: v for k, v in tb.items() if k not in ("start_dt", "end_dt")}},
            expected_conditions={"requirement": "Comparable timestamps on both claims"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["missing_temporal_observation"],
            uncertainty_and_limitations=(
                "Temporal comparison suppressed: one linked claim lacks a resolved timestamp."
            ),
            human_review_required=False,
        )

    # Guard: SAME_ENTITY pairs do NOT assert simultaneity unless sharing an event_reference
    same_ev, ev_ctx = _shared_event_context(claim_a, claim_b, rel)
    if rel.relationship_type == "SAME_ENTITY" and not same_ev:
        return None

    # Incompatible timestamp semantic classes (e.g. EXIF_CAPTURE vs FILE_MODIFIED / UPLOAD_TIME)
    cls_a = ta["timestamp_class"]
    cls_b = tb["timestamp_class"]
    if (
        cls_a != cls_b
        and {cls_a, cls_b} == {"EVENT_CAPTURE", "FILESYSTEM_MOD"}
    ):
        return _make_finding(
            conflict_category="TEMPORAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="temporal_incompatible_timestamp_types",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={
                "claim_a_type": ta["timestamp_type"],
                "claim_b_type": tb["timestamp_type"],
                "raw_a": ta["raw_utc"],
                "raw_b": tb["raw_utc"],
            },
            expected_conditions={"requirement": "Compatible timestamp semantic classes"},
            supporting_observations=[{"claim_id": claim_a.id, "timestamp_type": ta["timestamp_type"]}],
            contradicting_observations=[{"claim_id": claim_b.id, "timestamp_type": tb["timestamp_type"]}],
            suppression_reasons=["incompatible_timestamp_types"],
            uncertainty_and_limitations=(
                "Capture/event timestamps and filesystem modification/upload timestamps represent "
                "distinct lifecycle events and cannot be treated as contradictory."
            ),
            human_review_required=False,
        )

    # Timezone validity guard
    suppression_reasons: List[str] = []
    for side, td in (("a", ta), ("b", tb)):
        if td["timezone_status"] in _UNRELIABLE_TIMEZONE_STATUSES or td["start_dt"] is None:
            suppression_reasons.append(f"unreliable_or_unknown_timezone_{side}:{td['timezone_status']}")
        if td["alignment_status"] in _SUPPRESSED_ALIGNMENT_STATUSES:
            if td["alignment_status"] == "INSUFFICIENT_ANCHORS":
                suppression_reasons.append("insufficient_clock_anchors")
            else:
                suppression_reasons.append(f"alignment_status_{td['alignment_status'].lower()}")

    # Cross-device unprocessed TemporalObservation clock skew guard
    dev_a = _norm_str(ta["source_device"])
    dev_b = _norm_str(tb["source_device"])
    cross_device = bool(dev_a and dev_b and dev_a != dev_b) or (
        not dev_a and not dev_b and claim_a.evidence_id != claim_b.evidence_id
    )
    if cross_device and (
        ta["alignment_status"] == "UNPROCESSED" or tb["alignment_status"] == "UNPROCESSED"
    ):
        suppression_reasons.append("unaligned_cross_device_clocks")

    if _is_manual_unverified(claim_a) or _is_manual_unverified(claim_b):
        suppression_reasons.append("unverified_manual_claim")
    if _is_uncertain_or_conditional(claim_a) or _is_uncertain_or_conditional(claim_b):
        suppression_reasons.append("uncertain_or_conditional_claim")

    if suppression_reasons:
        return _make_finding(
            conflict_category="TEMPORAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="temporal_reliability_suppression",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={
                "raw_a": ta["timestamp_raw"],
                "raw_b": tb["timestamp_raw"],
                "aligned_a": ta["aligned_utc"],
                "aligned_b": tb["aligned_utc"],
                "alignment_status_a": ta["alignment_status"],
                "alignment_status_b": tb["alignment_status"],
                "timezone_status_a": ta["timezone_status"],
                "timezone_status_b": tb["timezone_status"],
            },
            expected_conditions={"requirement": "Timezone-resolved and clock-aligned observations"},
            supporting_observations=[{"claim_id": claim_a.id, "raw": ta["timestamp_raw"]}],
            contradicting_observations=[{"claim_id": claim_b.id, "raw": tb["timestamp_raw"]}],
            suppression_reasons=suppression_reasons,
            uncertainty_and_limitations=(
                "Temporal comparison suppressed due to unresolved timezone, insufficient clock anchors, "
                "unaligned cross-device clocks, or unverified/uncertain claim status."
            ),
            human_review_required=False,
        )

    a_start = ta["start_dt"].timestamp()
    a_end = ta["end_dt"].timestamp()
    b_start = tb["start_dt"].timestamp()
    b_end = tb["end_dt"].timestamp()
    if a_end < a_start:
        a_start, a_end = a_end, a_start
    if b_end < b_start:
        b_start, b_end = b_end, b_start

    combined_uncertainty = float(ta["uncertainty_seconds"]) + float(tb["uncertainty_seconds"]) + float(
        config.temporal_margin_seconds
    )

    if rel.relationship_type == "CAUSAL_SEQUENCE":
        # Preserve directional cause (rel.source_claim_id) -> effect (rel.target_claim_id)
        if rel.source_claim_id == claim_b.id and rel.target_claim_id == claim_a.id:
            src_start, src_end, tgt_start, tgt_end = b_start, b_end, a_start, a_end
            src_info, tgt_info = tb, ta
            src_c, tgt_c = claim_b, claim_a
        else:
            src_start, src_end, tgt_start, tgt_end = a_start, a_end, b_start, b_end
            src_info, tgt_info = ta, tb
            src_c, tgt_c = claim_a, claim_b

        reversal_delta = src_start - tgt_end
        if reversal_delta <= 0.0:
            return None
        if reversal_delta <= combined_uncertainty:
            return _make_finding(
                conflict_category="TEMPORAL_INCONSISTENCY",
                decision_state="SUPPRESSED",
                severity="INFO",
                detection_rule="temporal_causal_uncertainty_overlap",
                supporting_claim_ids=[src_c.id],
                contradicting_claim_ids=[tgt_c.id],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "cause_claim_id": src_c.id,
                    "effect_claim_id": tgt_c.id,
                    "cause_utc": src_info["aligned_utc"] or src_info["raw_utc"],
                    "effect_utc": tgt_info["aligned_utc"] or tgt_info["raw_utc"],
                },
                expected_conditions={"constraint": "cause_timestamp <= effect_timestamp + uncertainty"},
                supporting_observations=[{"claim_id": src_c.id, "raw": src_info["timestamp_raw"]}],
                contradicting_observations=[{"claim_id": tgt_c.id, "raw": tgt_info["timestamp_raw"]}],
                suppression_reasons=["uncertainty_interval_overlap"],
                uncertainty_and_limitations=(
                    f"Apparent causal reversal ({reversal_delta:.3f}s) falls within combined GUM uncertainty "
                    f"({combined_uncertainty:.3f}s)."
                ),
                human_review_required=False,
                temporal_delta_seconds=round(reversal_delta, 4),
                combined_uncertainty_seconds=round(combined_uncertainty, 4),
            )

        excess = reversal_delta - combined_uncertainty
        severity = "CRITICAL" if excess >= 60.0 else ("HIGH" if excess >= 5.0 else "MEDIUM")
        return _make_finding(
            conflict_category="TEMPORAL_INCONSISTENCY",
            decision_state="DETECTED" if excess >= 5.0 else "REQUIRES_REVIEW",
            severity=severity,
            detection_rule="temporal_causal_order_reversal",
            supporting_claim_ids=[src_c.id],
            contradicting_claim_ids=[tgt_c.id],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={
                "cause_claim_id": src_c.id,
                "effect_claim_id": tgt_c.id,
                "cause_raw": src_info["timestamp_raw"],
                "cause_aligned_utc": src_info["aligned_utc"],
                "effect_raw": tgt_info["timestamp_raw"],
                "effect_aligned_utc": tgt_info["aligned_utc"],
            },
            expected_conditions={
                "constraint": f"Cause claim {src_c.id} must not follow effect claim {tgt_c.id} beyond uncertainty"
            },
            supporting_observations=[
                {"claim_id": src_c.id, "raw": src_info["timestamp_raw"], "aligned_utc": src_info["aligned_utc"]}
            ],
            contradicting_observations=[
                {"claim_id": tgt_c.id, "raw": tgt_info["timestamp_raw"], "aligned_utc": tgt_info["aligned_utc"]}
            ],
            suppression_reasons=[],
            uncertainty_and_limitations=(
                f"Causal sequence violation of {reversal_delta:.3f}s exceeds combined uncertainty "
                f"{combined_uncertainty:.3f}s; requires manual review of causal linkage assumptions."
            ),
            human_review_required=True,
            temporal_delta_seconds=round(reversal_delta, 4),
            combined_uncertainty_seconds=round(combined_uncertainty, 4),
        )

    # Simultaneous event comparison (SAME_EVENT, matching event_reference, or CROSS_MODAL_REFERENCE)
    raw_delta = max(0.0, b_start - a_end, a_start - b_end)
    if raw_delta == 0.0:
        return None

    if raw_delta <= combined_uncertainty:
        return _make_finding(
            conflict_category="TEMPORAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="temporal_uncertainty_interval_overlap",
            supporting_claim_ids=[claim_a.id],
            contradicting_claim_ids=[claim_b.id],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={
                "raw_a": ta["timestamp_raw"],
                "raw_b": tb["timestamp_raw"],
                "aligned_a": ta["aligned_utc"],
                "aligned_b": tb["aligned_utc"],
                "uncertainty_a_s": ta["uncertainty_seconds"],
                "uncertainty_b_s": tb["uncertainty_seconds"],
            },
            expected_conditions={"max_consistent_delta_s": round(combined_uncertainty, 4)},
            supporting_observations=[{"claim_id": claim_a.id, "timestamp_raw": ta["timestamp_raw"]}],
            contradicting_observations=[{"claim_id": claim_b.id, "timestamp_raw": tb["timestamp_raw"]}],
            suppression_reasons=["uncertainty_interval_overlap"],
            uncertainty_and_limitations=(
                f"Observed delta ({raw_delta:.3f}s) is within combined uncertainty bounds ({combined_uncertainty:.3f}s)."
            ),
            human_review_required=False,
            temporal_delta_seconds=round(raw_delta, 4),
            combined_uncertainty_seconds=round(combined_uncertainty, 4),
        )

    excess = raw_delta - combined_uncertainty
    if excess >= 3600.0:
        severity = "CRITICAL"
    elif excess >= 300.0:
        severity = "HIGH"
    elif excess >= 10.0:
        severity = "MEDIUM"
    else:
        severity = "LOW"

    needs_margin_review = (
        excess < 5.0
        or claim_a.verification_status == "DISPUTED"
        or claim_b.verification_status == "DISPUTED"
    )
    decision_state = "REQUIRES_REVIEW" if needs_margin_review else "DETECTED"

    return _make_finding(
        conflict_category="TEMPORAL_INCONSISTENCY",
        decision_state=decision_state,
        severity=severity,
        detection_rule="temporal_non_overlapping_same_event",
        supporting_claim_ids=[claim_a.id],
        contradicting_claim_ids=[claim_b.id],
        involved_evidence_ids=ev_ids,
        involved_claim_ids=claim_ids,
        relationship_id=rel.id,
        observed_values={
            "event_context": ev_ctx,
            "raw_a": ta["timestamp_raw"],
            "raw_b": tb["timestamp_raw"],
            "aligned_a": ta["aligned_utc"] or ta["raw_utc"],
            "aligned_b": tb["aligned_utc"] or tb["raw_utc"],
            "clock_offset_a_s": ta["clock_offset_seconds"],
            "clock_offset_b_s": tb["clock_offset_seconds"],
            "uncertainty_a_s": ta["uncertainty_seconds"],
            "uncertainty_b_s": tb["uncertainty_seconds"],
        },
        expected_conditions={
            "max_consistent_delta_s": round(combined_uncertainty, 4),
            "relationship_type": rel.relationship_type,
        },
        supporting_observations=[
            {"claim_id": claim_a.id, "raw": ta["timestamp_raw"], "aligned_utc": ta["aligned_utc"]}
        ],
        contradicting_observations=[
            {"claim_id": claim_b.id, "raw": tb["timestamp_raw"], "aligned_utc": tb["aligned_utc"]}
        ],
        suppression_reasons=[],
        uncertainty_and_limitations=(
            f"Same-event intervals diverge by {raw_delta:.3f}s exceeding combined uncertainty "
            f"{combined_uncertainty:.3f}s. Assumes clock model accuracy and true shared event linkage."
        ),
        human_review_required=True,
        temporal_delta_seconds=round(raw_delta, 4),
        combined_uncertainty_seconds=round(combined_uncertainty, 4),
    )


# ---------------------------------------------------------------------------
# Modular Evaluator 2: Semantic Contradiction Detector
# ---------------------------------------------------------------------------

def semantic_conflict_detector(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    rel: EvidenceRelationship,
    ctx: CaseConflictContext,
    config: ConflictDetectionConfig,
) -> Optional[Dict[str, Any]]:
    """Detect structured polarity or mutually exclusive object-value contradictions."""
    pred_a = _canonical_predicate(claim_a.predicate)
    pred_b = _canonical_predicate(claim_b.predicate)
    if not pred_a or not pred_b or pred_a != pred_b:
        return None

    val_a = _norm_value_phrase(claim_a.object_value)
    val_b = _norm_value_phrase(claim_b.object_value)
    if not val_a or not val_b:
        return None

    if not _subjects_compatible(claim_a, claim_b):
        return None

    claim_ids = [claim_a.id, claim_b.id]
    ev_ids = [claim_a.evidence_id, claim_b.evidence_id]

    tok_a = _norm_tokens(claim_a.object_value)
    tok_b = _norm_tokens(claim_b.object_value)
    values_equivalent = val_a == val_b or (val_a in val_b or val_b in val_a)
    antonym_hit = any(b_t in _ANTONYM_LOOKUP.get(a_t, set()) for a_t in tok_a for b_t in tok_b)
    polarity_flip = {claim_a.polarity, claim_b.polarity} == {"affirmative", "negative"}

    is_candidate_opposition = False
    rule_name = ""
    if values_equivalent and polarity_flip:
        is_candidate_opposition = True
        rule_name = "semantic_polarity_contradiction"
    elif antonym_hit:
        is_candidate_opposition = True
        rule_name = "semantic_antonym_value_contradiction"
    elif (
        pred_a in _MUTEX_PREDICATES
        and not values_equivalent
        and bool(tok_a - tok_b)
        and bool(tok_b - tok_a)
        and claim_a.polarity == "affirmative"
        and claim_b.polarity == "affirmative"
    ):
        is_candidate_opposition = True
        rule_name = "semantic_mutually_exclusive_value"

    if not is_candidate_opposition:
        return None

    # Now apply epistemic suppression gates BEFORE flagging any conflict
    suppression_reasons: List[str] = []
    if _is_manual_unverified(claim_a) or _is_manual_unverified(claim_b):
        suppression_reasons.append("unverified_manual_claim")
    if _is_uncertain_or_conditional(claim_a) or _is_uncertain_or_conditional(claim_b):
        suppression_reasons.append("uncertain_conditional_or_hypothetical_claim")

    # Separate-event guard for SAME_ENTITY (e.g. door locked at 08:00 vs unlocked at 12:00)
    ev_ref_a = _norm_value_phrase(claim_a.event_reference)
    ev_ref_b = _norm_value_phrase(claim_b.event_reference)
    if rel.relationship_type == "SAME_ENTITY":
        if ev_ref_a and ev_ref_b and ev_ref_a != ev_ref_b:
            suppression_reasons.append("distinct_event_context")
        else:
            ta = _extract_temporal_bounds(claim_a, ctx)
            tb = _extract_temporal_bounds(claim_b, ctx)
            if ta["start_dt"] and tb["start_dt"]:
                delta = abs(ta["start_dt"].timestamp() - tb["start_dt"].timestamp())
                comb_u = ta["uncertainty_seconds"] + tb["uncertainty_seconds"]
                if delta > comb_u + 1.0 and not (ev_ref_a and ev_ref_a == ev_ref_b):
                    suppression_reasons.append("distinct_temporal_state_observations")

    if suppression_reasons:
        return _make_finding(
            conflict_category="SEMANTIC_CONTRADICTION",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule=f"{rule_name}_suppressed",
            supporting_claim_ids=[claim_a.id],
            contradicting_claim_ids=[claim_b.id],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={
                "subject_a": claim_a.subject,
                "subject_b": claim_b.subject,
                "predicate": pred_a,
                "value_a": claim_a.object_value,
                "value_b": claim_b.object_value,
                "polarity_a": claim_a.polarity,
                "polarity_b": claim_b.polarity,
            },
            expected_conditions={"requirement": "Verified assertive claims within the same event/state scope"},
            supporting_observations=[{"claim_id": claim_a.id, "claim_text": claim_a.claim_text}],
            contradicting_observations=[{"claim_id": claim_b.id, "claim_text": claim_b.claim_text}],
            suppression_reasons=suppression_reasons,
            uncertainty_and_limitations=(
                "Semantic opposition suppressed due to unverified manual claim, uncertain/conditional/hypothetical "
                "qualification, or distinct event/temporal contexts."
            ),
            human_review_required=False,
        )

    # Low-confidence OCR/ASR semantic claims defer to cross-modal or suppress
    for c in (claim_a, claim_b):
        if _is_ocr_or_asr(c) and (
            c.extraction_confidence is None or c.extraction_confidence < config.ocr_confidence_threshold
        ):
            return _make_finding(
                conflict_category="SEMANTIC_CONTRADICTION",
                decision_state="SUPPRESSED",
                severity="INFO",
                detection_rule="semantic_low_confidence_ocr_asr_suppressed",
                supporting_claim_ids=[claim_a.id],
                contradicting_claim_ids=[claim_b.id],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "predicate": pred_a,
                    "value_a": claim_a.object_value,
                    "value_b": claim_b.object_value,
                    "extraction_confidence_a": claim_a.extraction_confidence,
                    "extraction_confidence_b": claim_b.extraction_confidence,
                },
                expected_conditions={"min_ocr_asr_confidence": config.ocr_confidence_threshold},
                supporting_observations=[{"claim_id": claim_a.id, "claim_text": claim_a.claim_text}],
                contradicting_observations=[{"claim_id": claim_b.id, "claim_text": claim_b.claim_text}],
                suppression_reasons=["low_confidence_ocr_or_asr"],
                uncertainty_and_limitations=(
                    f"Semantic assertion relies on OCR/ASR below confidence threshold ({config.ocr_confidence_threshold})."
                ),
                human_review_required=False,
            )

    disputed = claim_a.verification_status == "DISPUTED" or claim_b.verification_status == "DISPUTED"
    decision_state = "REQUIRES_REVIEW" if disputed else "DETECTED"
    severity = "HIGH" if polarity_flip or antonym_hit or pred_a in ("location", "access_status") else "MEDIUM"

    return _make_finding(
        conflict_category="SEMANTIC_CONTRADICTION",
        decision_state=decision_state,
        severity=severity,
        detection_rule=rule_name,
        supporting_claim_ids=[claim_a.id],
        contradicting_claim_ids=[claim_b.id],
        involved_evidence_ids=ev_ids,
        involved_claim_ids=claim_ids,
        relationship_id=rel.id,
        observed_values={
            "subject_a": claim_a.subject,
            "subject_b": claim_b.subject,
            "predicate": pred_a,
            "value_a": claim_a.object_value,
            "value_b": claim_b.object_value,
            "polarity_a": claim_a.polarity,
            "polarity_b": claim_b.polarity,
        },
        expected_conditions={
            "constraint": f"Same-context claims for '{pred_a}' should agree in polarity and compatible value"
        },
        supporting_observations=[
            {"claim_id": claim_a.id, "polarity": claim_a.polarity, "claim_text": claim_a.claim_text}
        ],
        contradicting_observations=[
            {"claim_id": claim_b.id, "polarity": claim_b.polarity, "claim_text": claim_b.claim_text}
        ],
        suppression_reasons=[],
        uncertainty_and_limitations=(
            "Deterministic structural contradiction over normalized subject/predicate/object/polarity. "
            "Does not resolve which claim is factually accurate or rule out unmodeled contextual nuance."
        ),
        human_review_required=True,
    )


# ---------------------------------------------------------------------------
# Modular Evaluator 3: Provenance Inconsistency Detector
# ---------------------------------------------------------------------------

def _is_benign_transform_pair(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    prov_a: Optional[Provenance],
    prov_b: Optional[Provenance],
) -> Optional[str]:
    for c in (claim_a, claim_b):
        sf = (c.source_field or "").lower()
        ct = (c.claim_type or "").lower()
        if any(b in sf or b in ct for b in _BENIGN_TRANSFORMS):
            return sf or ct
    for prov in (prov_a, prov_b):
        if not prov:
            continue
        for entry in prov.transformation_history or []:
            op = _norm_str(
                entry.get("operation") or entry.get("transform") or entry.get("type")
                if isinstance(entry, dict)
                else str(entry)
            ).replace(" ", "_")
            if op in _BENIGN_TRANSFORMS:
                # Only treat as benign suppression when no compromised integrity is present
                if prov.integrity_status in ("verified", "pending", "valid"):
                    return op
    return None


def provenance_conflict_detector(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    rel: EvidenceRelationship,
    ctx: CaseConflictContext,
    config: ConflictDetectionConfig,
) -> Optional[Dict[str, Any]]:
    """Detect verified provenance, device, hash, or custody inconsistencies while ignoring benign transforms."""
    ev_a = ctx.evidence_by_id.get(claim_a.evidence_id)
    ev_b = ctx.evidence_by_id.get(claim_b.evidence_id)
    prov_a = ctx.provenance_by_ev_id.get(claim_a.evidence_id)
    prov_b = ctx.provenance_by_ev_id.get(claim_b.evidence_id)

    claim_ids = [claim_a.id, claim_b.id]
    ev_ids = [claim_a.evidence_id, claim_b.evidence_id]
    caveat = (
        "SHA-256 verification establishes file integrity only from system ingestion onward; "
        "EXIF and device metadata are neither tamper-proof nor standalone proof of authenticity."
    )

    # Check explicit integrity failure first
    for ev_id, prov in ((claim_a.evidence_id, prov_a), (claim_b.evidence_id, prov_b)):
        if prov and prov.integrity_status and prov.integrity_status.lower() not in (
            "verified",
            "pending",
            "valid",
            "unknown",
        ):
            return _make_finding(
                conflict_category="PROVENANCE_INCONSISTENCY",
                decision_state="DETECTED",
                severity="CRITICAL",
                detection_rule="provenance_integrity_status_failure",
                supporting_claim_ids=[],
                contradicting_claim_ids=claim_ids,
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "evidence_id": ev_id,
                    "integrity_status": prov.integrity_status,
                },
                expected_conditions={"integrity_status": "verified"},
                supporting_observations=[],
                contradicting_observations=[{"evidence_id": ev_id, "integrity_status": prov.integrity_status}],
                suppression_reasons=[],
                uncertainty_and_limitations=caveat,
                human_review_required=True,
            )

    if _is_manual_unverified(claim_a) or _is_manual_unverified(claim_b):
        if rel.relationship_type == "SAME_DEVICE":
            return _make_finding(
                conflict_category="PROVENANCE_INCONSISTENCY",
                decision_state="SUPPRESSED",
                severity="INFO",
                detection_rule="provenance_unverified_manual_suppressed",
                supporting_claim_ids=[],
                contradicting_claim_ids=[],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={},
                expected_conditions={"requirement": "Verified claim provenance"},
                supporting_observations=[],
                contradicting_observations=[],
                suppression_reasons=["unverified_manual_claim"],
                uncertainty_and_limitations=caveat,
                human_review_required=False,
            )
        return None

    # Benign transformation check
    benign_op = _is_benign_transform_pair(claim_a, claim_b, prov_a, prov_b)
    if benign_op is not None and not (
        ev_a and ev_b and ev_a.source_device and ev_b.source_device and _norm_str(ev_a.source_device) != _norm_str(ev_b.source_device) and rel.relationship_type == "SAME_DEVICE"
    ):
        return _make_finding(
            conflict_category="PROVENANCE_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="provenance_benign_transform_suppressed",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"benign_transform": benign_op},
            expected_conditions={"requirement": "Ignore benign ingestion/decoding/orientation transformations"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["benign_ingestion_or_decoding_transformation"],
            uncertainty_and_limitations=f"Suppressed benign transformation '{benign_op}'. {caveat}",
            human_review_required=False,
        )

    pred_a = _canonical_predicate(claim_a.predicate)
    pred_b = _canonical_predicate(claim_b.predicate)
    # Device identity conflict on SAME_DEVICE or device_id claims
    dev_a = _norm_str(ev_a.source_device if ev_a else None)
    dev_b = _norm_str(ev_b.source_device if ev_b else None)
    if rel.relationship_type == "SAME_DEVICE":
        if not dev_a or not dev_b or "unknown" in (dev_a, dev_b):
            return _make_finding(
                conflict_category="PROVENANCE_INCONSISTENCY",
                decision_state="SUPPRESSED",
                severity="INFO",
                detection_rule="provenance_missing_device_suppressed",
                supporting_claim_ids=[],
                contradicting_claim_ids=[],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "source_device_a": ev_a.source_device if ev_a else None,
                    "source_device_b": ev_b.source_device if ev_b else None,
                },
                expected_conditions={"requirement": "Missing device metadata never implies tampering"},
                supporting_observations=[],
                contradicting_observations=[],
                suppression_reasons=["missing_provenance_metadata"],
                uncertainty_and_limitations=caveat,
                human_review_required=False,
            )
        if dev_a != dev_b:
            return _make_finding(
                conflict_category="PROVENANCE_INCONSISTENCY",
                decision_state="DETECTED",
                severity="HIGH",
                detection_rule="provenance_same_device_source_mismatch",
                supporting_claim_ids=[claim_a.id],
                contradicting_claim_ids=[claim_b.id],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "source_device_a": ev_a.source_device if ev_a else None,
                    "source_device_b": ev_b.source_device if ev_b else None,
                },
                expected_conditions={"constraint": "Evidence linked via SAME_DEVICE must share compatible source_device"},
                supporting_observations=[{"evidence_id": claim_a.evidence_id, "source_device": ev_a.source_device if ev_a else None}],
                contradicting_observations=[{"evidence_id": claim_b.evidence_id, "source_device": ev_b.source_device if ev_b else None}],
                suppression_reasons=[],
                uncertainty_and_limitations=caveat,
                human_review_required=True,
            )

    if pred_a == "device_id" and pred_b == "device_id":
        val_a = _norm_value_phrase(claim_a.object_value)
        val_b = _norm_value_phrase(claim_b.object_value)
        if val_a and val_b and val_a != val_b and val_a not in val_b and val_b not in val_a:
            return _make_finding(
                conflict_category="PROVENANCE_INCONSISTENCY",
                decision_state="DETECTED",
                severity="HIGH",
                detection_rule="provenance_claim_device_mismatch",
                supporting_claim_ids=[claim_a.id],
                contradicting_claim_ids=[claim_b.id],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={
                    "device_claim_a": claim_a.object_value,
                    "device_claim_b": claim_b.object_value,
                },
                expected_conditions={"constraint": "Compatible device attribution across linked provenance claims"},
                supporting_observations=[{"claim_id": claim_a.id, "device": claim_a.object_value}],
                contradicting_observations=[{"claim_id": claim_b.id, "device": claim_b.object_value}],
                suppression_reasons=[],
                uncertainty_and_limitations=caveat,
                human_review_required=True,
            )

    return None


# ---------------------------------------------------------------------------
# Modular Evaluator 4: Cross-Modal Conflict Detector
# ---------------------------------------------------------------------------

def cross_modal_conflict_detector(
    claim_a: EvidenceClaim,
    claim_b: EvidenceClaim,
    rel: EvidenceRelationship,
    ctx: CaseConflictContext,
    config: ConflictDetectionConfig,
) -> Optional[Dict[str, Any]]:
    """Evaluate verified cross-modal pairs grounded to a shared event without equating similarity to identity."""
    if _norm_str(claim_a.modality) == _norm_str(claim_b.modality):
        return None

    claim_ids = [claim_a.id, claim_b.id]
    ev_ids = [claim_a.evidence_id, claim_b.evidence_id]

    # CLIP / visual embedding similarity alone MUST be suppressed
    for c in (claim_a, claim_b):
        ct = (c.claim_type or "").lower()
        em = (c.extraction_method or "").lower()
        if "clip" in em or "visual_similarity" in ct or "embedding_similarity" in ct:
            return _make_finding(
                conflict_category="CROSS_MODAL_INCONSISTENCY",
                decision_state="SUPPRESSED",
                severity="INFO",
                detection_rule="cross_modal_clip_similarity_suppressed",
                supporting_claim_ids=[],
                contradicting_claim_ids=[],
                involved_evidence_ids=ev_ids,
                involved_claim_ids=claim_ids,
                relationship_id=rel.id,
                observed_values={"modality_a": claim_a.modality, "modality_b": claim_b.modality},
                expected_conditions={"requirement": "CLIP similarity alone never implies identity or contradiction"},
                supporting_observations=[],
                contradicting_observations=[],
                suppression_reasons=["clip_similarity_without_deterministic_identity"],
                uncertainty_and_limitations=(
                    "Visual embedding similarity signals cannot establish object identity or cross-modal conflict."
                ),
                human_review_required=False,
            )

    if _is_manual_unverified(claim_a) or _is_manual_unverified(claim_b):
        return _make_finding(
            conflict_category="CROSS_MODAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="cross_modal_unverified_manual_suppressed",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"modality_a": claim_a.modality, "modality_b": claim_b.modality},
            expected_conditions={"requirement": "Verified claims"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["unverified_manual_claim"],
            uncertainty_and_limitations="Unverified investigator claim cannot assert a cross-modal conflict.",
            human_review_required=False,
        )

    # Low-confidence OCR / ASR guard
    low_conf_sides: List[Dict[str, Any]] = []
    marginal_conf = False
    for c in (claim_a, claim_b):
        if _is_ocr_or_asr(c):
            conf = c.extraction_confidence
            if conf is None or conf < config.ocr_confidence_threshold:
                low_conf_sides.append({"claim_id": c.id, "confidence": conf, "modality": c.modality})
            elif conf < 0.75:
                marginal_conf = True

    if low_conf_sides:
        return _make_finding(
            conflict_category="CROSS_MODAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="cross_modal_low_confidence_ocr_asr_suppressed",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"low_confidence_claims": low_conf_sides, "threshold": config.ocr_confidence_threshold},
            expected_conditions={"min_ocr_asr_confidence": config.ocr_confidence_threshold},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["low_confidence_ocr_or_asr"],
            uncertainty_and_limitations=(
                f"OCR/ASR extraction confidence falls below {config.ocr_confidence_threshold}; suppressed to avoid noise."
            ),
            human_review_required=False,
        )

    # Event grounding check
    same_ev, ev_ctx = _shared_event_context(claim_a, claim_b, rel)
    if not same_ev:
        ta = _extract_temporal_bounds(claim_a, ctx)
        tb = _extract_temporal_bounds(claim_b, ctx)
        if ta["start_dt"] and tb["start_dt"] and ta["alignment_status"] not in _SUPPRESSED_ALIGNMENT_STATUSES and tb["alignment_status"] not in _SUPPRESSED_ALIGNMENT_STATUSES:
            delta = abs(ta["start_dt"].timestamp() - tb["start_dt"].timestamp())
            comb_u = ta["uncertainty_seconds"] + tb["uncertainty_seconds"]
            if delta <= max(comb_u, 10.0):
                same_ev = True
                ev_ctx = "overlapping_event_window"

    if not same_ev:
        return _make_finding(
            conflict_category="CROSS_MODAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="cross_modal_missing_event_grounding",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"modality_a": claim_a.modality, "modality_b": claim_b.modality},
            expected_conditions={"requirement": "Shared event grounding across distinct modalities"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["missing_shared_event_grounding"],
            uncertainty_and_limitations="Cross-modal claims lack verified shared event grounding.",
            human_review_required=False,
        )

    if _is_uncertain_or_conditional(claim_a) or _is_uncertain_or_conditional(claim_b):
        return _make_finding(
            conflict_category="CROSS_MODAL_INCONSISTENCY",
            decision_state="SUPPRESSED",
            severity="INFO",
            detection_rule="cross_modal_uncertain_claim_suppressed",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=ev_ids,
            involved_claim_ids=claim_ids,
            relationship_id=rel.id,
            observed_values={"modality_a": claim_a.modality, "modality_b": claim_b.modality},
            expected_conditions={"requirement": "Assertive non-conditional claims"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["uncertain_conditional_or_hypothetical_claim"],
            uncertainty_and_limitations="Cross-modal claim contains conditional or uncertain qualification.",
            human_review_required=False,
        )

    pred_a = _canonical_predicate(claim_a.predicate)
    pred_b = _canonical_predicate(claim_b.predicate)
    val_a = _norm_value_phrase(claim_a.object_value)
    val_b = _norm_value_phrase(claim_b.object_value)
    if not pred_a or pred_a != pred_b or not val_a or not val_b:
        return None
    if not _subjects_compatible(claim_a, claim_b):
        return None

    tok_a = _norm_tokens(claim_a.object_value)
    tok_b = _norm_tokens(claim_b.object_value)
    values_equiv = val_a == val_b or val_a in val_b or val_b in val_a
    antonym_hit = any(b_t in _ANTONYM_LOOKUP.get(a_t, set()) for a_t in tok_a for b_t in tok_b)
    polarity_flip = {claim_a.polarity, claim_b.polarity} == {"affirmative", "negative"}

    contradiction = (
        (values_equiv and polarity_flip)
        or antonym_hit
        or (
            pred_a in _MUTEX_PREDICATES
            and not values_equiv
            and bool(tok_a - tok_b)
            and bool(tok_b - tok_a)
            and claim_a.polarity == "affirmative"
            and claim_b.polarity == "affirmative"
        )
    )
    if not contradiction:
        return None

    decision_state = "REQUIRES_REVIEW" if (
        marginal_conf or claim_a.verification_status == "DISPUTED" or claim_b.verification_status == "DISPUTED"
    ) else "DETECTED"

    return _make_finding(
        conflict_category="CROSS_MODAL_INCONSISTENCY",
        decision_state=decision_state,
        severity="HIGH",
        detection_rule="cross_modal_grounded_attribute_mismatch",
        supporting_claim_ids=[claim_a.id],
        contradicting_claim_ids=[claim_b.id],
        involved_evidence_ids=ev_ids,
        involved_claim_ids=claim_ids,
        relationship_id=rel.id,
        observed_values={
            "event_context": ev_ctx,
            "modality_a": claim_a.modality,
            "modality_b": claim_b.modality,
            "predicate": pred_a,
            "value_a": claim_a.object_value,
            "value_b": claim_b.object_value,
            "confidence_a": claim_a.extraction_confidence,
            "confidence_b": claim_b.extraction_confidence,
        },
        expected_conditions={
            "constraint": f"Same-event cross-modal claims for '{pred_a}' should be mutually consistent"
        },
        supporting_observations=[
            {"claim_id": claim_a.id, "modality": claim_a.modality, "text": claim_a.claim_text}
        ],
        contradicting_observations=[
            {"claim_id": claim_b.id, "modality": claim_b.modality, "text": claim_b.claim_text}
        ],
        suppression_reasons=[],
        uncertainty_and_limitations=(
            "Cross-modal discrepancy detected across distinct evidence modalities. Requires investigator inspection "
            "to distinguish logging artifacts, clock drift, OCR errors, or genuine event divergence."
        ),
        human_review_required=True,
    )


# ---------------------------------------------------------------------------
# Modular Evaluator 5: Corroboration Assessment
# ---------------------------------------------------------------------------

def corroboration_assessment(
    rel: Optional[EvidenceRelationship],
    claim_group: List[EvidenceClaim],
    prior_findings: List[Dict[str, Any]],
    ctx: CaseConflictContext,
) -> Optional[Dict[str, Any]]:
    """Report INSUFFICIENT_CORROBORATION without misclassifying missing support as contradiction."""
    if not claim_group:
        return None

    if rel is not None:
        # Emit explicit INSUFFICIENT_CORROBORATION on a verified relationship only if zero evaluators
        # found anything actionable AND claims lack substantive shared temporal/semantic/provenance overlap.
        if prior_findings:
            return None
        c_a, c_b = claim_group[0], claim_group[1]
        ta = _extract_temporal_bounds(c_a, ctx)
        tb = _extract_temporal_bounds(c_b, ctx)
        pred_a = _canonical_predicate(c_a.predicate)
        pred_b = _canonical_predicate(c_b.predicate)
        if ta["has_temporal"] and tb["has_temporal"]:
            return None
        if pred_a and pred_a == pred_b and c_a.object_value and c_b.object_value:
            return None
        return _make_finding(
            conflict_category="INSUFFICIENT_CORROBORATION",
            decision_state="INSUFFICIENT_INFORMATION",
            severity="INFO",
            detection_rule="corroboration_relationship_missing_comparable_attributes",
            supporting_claim_ids=[],
            contradicting_claim_ids=[],
            involved_evidence_ids=[c_a.evidence_id, c_b.evidence_id],
            involved_claim_ids=[c_a.id, c_b.id],
            relationship_id=rel.id,
            observed_values={"relationship_type": rel.relationship_type},
            expected_conditions={"requirement": "Comparable temporal, semantic, or provenance attributes"},
            supporting_observations=[],
            contradicting_observations=[],
            suppression_reasons=["insufficient_comparable_attributes"],
            uncertainty_and_limitations=(
                "Relationship lacks sufficient comparable attributes for conflict analysis; not a contradiction."
            ),
            human_review_required=False,
        )

    # Single-source case-level check (relationship_id is None)
    ev_ids = sorted({c.evidence_id for c in claim_group})
    claim_ids = sorted({c.id for c in claim_group})
    return _make_finding(
        conflict_category="INSUFFICIENT_CORROBORATION",
        decision_state="INSUFFICIENT_INFORMATION",
        severity="INFO",
        detection_rule="corroboration_single_source_only",
        supporting_claim_ids=claim_ids,
        contradicting_claim_ids=[],
        involved_evidence_ids=ev_ids,
        involved_claim_ids=claim_ids,
        relationship_id=None,
        observed_values={
            "distinct_evidence_sources": len(ev_ids),
            "claim_count": len(claim_ids),
        },
        expected_conditions={"min_independent_evidence_sources": 2},
        supporting_observations=[{"claim_id": cid} for cid in claim_ids],
        contradicting_observations=[],
        suppression_reasons=["single_source_only"],
        uncertainty_and_limitations=(
            "Only a single evidence source supports these active claims without independent corroborating evidence. "
            "Insufficient corroboration is NOT a contradiction or proof of fabrication."
        ),
        human_review_required=False,
    )


# ---------------------------------------------------------------------------
# Case Orchestration & Persistence
# ---------------------------------------------------------------------------

def _load_case_context(db: Session, case_id: int) -> CaseConflictContext:
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    claims = db.query(EvidenceClaim).filter(EvidenceClaim.case_id == case_id).all()
    evidences = db.query(Evidence).filter(Evidence.case_id == case_id).all()
    ev_ids = [ev.id for ev in evidences]

    provs = (
        db.query(Provenance).filter(Provenance.evidence_id.in_(ev_ids)).all()
        if ev_ids
        else []
    )
    feats = (
        db.query(ExtractedFeature).filter(ExtractedFeature.evidence_id.in_(ev_ids)).all()
        if ev_ids
        else []
    )
    logs = (
        db.query(ProcessingLog).filter(ProcessingLog.evidence_id.in_(ev_ids)).all()
        if ev_ids
        else []
    )
    obs = db.query(TemporalObservation).filter(TemporalObservation.case_id == case_id).all()
    rels = (
        db.query(EvidenceRelationship)
        .filter(EvidenceRelationship.case_id == case_id)
        .order_by(EvidenceRelationship.id.asc())
        .all()
    )
    vers = (
        db.query(RelationshipVerification)
        .filter(
            RelationshipVerification.case_id == case_id,
            RelationshipVerification.is_current.is_(True),
        )
        .all()
    )

    logs_by_ev: Dict[int, List[ProcessingLog]] = {}
    for lg in logs:
        logs_by_ev.setdefault(lg.evidence_id, []).append(lg)

    latest_ver_by_rel: Dict[int, RelationshipVerification] = {}
    for v in vers:
        if v.relationship_id is not None:
            latest_ver_by_rel[v.relationship_id] = v

    return CaseConflictContext(
        case_id=case_id,
        claims_by_id={c.id: c for c in claims},
        evidence_by_id={e.id: e for e in evidences},
        provenance_by_ev_id={p.evidence_id: p for p in provs},
        features_by_ev_id={f.evidence_id: f for f in feats},
        logs_by_ev_id=logs_by_ev,
        obs_by_id={o.id: o for o in obs},
        latest_ver_by_rel_id=latest_ver_by_rel,
        all_relationships=rels,
    )


def _is_relationship_eligible(
    rel: EvidenceRelationship,
    ctx: CaseConflictContext,
) -> Tuple[bool, Optional[str]]:
    if rel.link_status != "RELATED":
        return False, f"ineligible_link_status:{rel.link_status}"
    if rel.review_status == "REJECTED":
        return False, "relationship_rejected_by_analyst"

    latest_ver = ctx.latest_ver_by_rel_id.get(rel.id)
    if latest_ver is not None and latest_ver.decision_status in ("REJECTED", "INSUFFICIENT_INFORMATION"):
        return False, f"verification_decision_status:{latest_ver.decision_status}"

    src = ctx.claims_by_id.get(rel.source_claim_id)
    tgt = ctx.claims_by_id.get(rel.target_claim_id)
    if src is None or tgt is None:
        return False, "missing_linked_claim"
    if src.is_superseded or tgt.is_superseded or src.superseded_by_claim_id or tgt.superseded_by_claim_id:
        return False, "superseded_claim"
    if src.verification_status == "REJECTED" or tgt.verification_status == "REJECTED":
        return False, "rejected_claim"
    return True, None


def _persist_finding(
    db: Session,
    case_id: int,
    finding: Dict[str, Any],
    config: ConflictDetectionConfig,
    counters: Dict[str, int],
) -> ConflictAssessment:
    rel_id = finding["relationship_id"]
    cat = finding["conflict_category"]

    query = db.query(ConflictAssessment).filter(
        ConflictAssessment.case_id == case_id,
        ConflictAssessment.conflict_category == cat,
        ConflictAssessment.detection_method == DETECTION_METHOD,
        ConflictAssessment.is_current.is_(True),
    )
    if rel_id is not None:
        query = query.filter(ConflictAssessment.relationship_id == rel_id)
    else:
        query = query.filter(ConflictAssessment.relationship_id.is_(None))

    existing_rows = query.order_by(ConflictAssessment.id.asc()).all()
    if rel_id is None:
        existing_rows = [
            r for r in existing_rows if sorted(r.involved_claim_ids or []) == finding["involved_claim_ids"]
        ]

    # Check if an analyst has already reviewed this finding
    analyst_rows = [
        r
        for r in existing_rows
        if r.assessment_status in _ANALYST_PRESERVED_STATUSES or bool(r.reviewer_decision)
    ]
    if analyst_rows:
        counters["preserved_analyst_decisions"] += 1
        counters["preserved_existing_decisions"] += 1
        preserved = analyst_rows[-1]
        hist = list(preserved.evaluation_history or [])
        entry = {
            "detector_version": config.detector_version,
            "evaluated_at": _utc_now_iso(),
            "note": "Analyst review decision preserved without overwrite.",
            "detector_proposed_state": finding["decision_state"],
            "detector_proposed_severity": finding["severity"],
        }
        if not hist or hist[-1].get("detector_version") != config.detector_version:
            hist.append(entry)
            preserved.evaluation_history = hist[-config.max_history_entries :]
        return preserved

    same_ver = [r for r in existing_rows if r.model_or_rule_version == config.detector_version]
    if same_ver:
        current = same_ver[-1]
        unchanged = (
            current.decision_state == finding["decision_state"]
            and current.severity == finding["severity"]
            and bool(current.is_conflict) == bool(finding["is_conflict"])
            and list(current.suppression_reasons or []) == finding["suppression_reasons"]
            and (current.observed_values or {}) == finding["observed_values"]
        )
        counters["preserved_existing_decisions"] += 1
        if unchanged:
            return current

        current.is_conflict = finding["is_conflict"]
        current.decision_state = finding["decision_state"]
        current.severity = finding["severity"]
        current.assessment_status = finding["assessment_status"]
        current.involved_evidence_ids = finding["involved_evidence_ids"]
        current.involved_claim_ids = finding["involved_claim_ids"]
        current.supporting_claim_ids = finding["supporting_claim_ids"]
        current.contradicting_claim_ids = finding["contradicting_claim_ids"]
        current.supporting_observations = finding["supporting_observations"]
        current.contradicting_observations = finding["contradicting_observations"]
        current.suppression_reasons = finding["suppression_reasons"]
        current.observed_values = finding["observed_values"]
        current.expected_conditions = finding["expected_conditions"]
        current.temporal_delta_seconds = finding["temporal_delta_seconds"]
        current.combined_uncertainty_seconds = finding["combined_uncertainty_seconds"]
        current.semantic_contradiction_score = finding["semantic_contradiction_score"]
        current.retrieval_similarity_score = finding["retrieval_similarity_score"]
        current.uncertainty_and_limitations = finding["uncertainty_and_limitations"]
        current.reasoning_trace = finding["reasoning_trace"]
        current.human_review_required = finding["human_review_required"]
        hist = list(current.evaluation_history or [])
        hist.append(
            {
                "detector_version": config.detector_version,
                "evaluated_at": _utc_now_iso(),
                "decision_state": finding["decision_state"],
                "severity": finding["severity"],
                "detection_rule": finding["detection_rule"],
            }
        )
        current.evaluation_history = hist[-config.max_history_entries :]
        return current

    # New detector version (or brand-new finding): insert new is_current=True row first, then supersede priors
    new_row = ConflictAssessment(
        case_id=case_id,
        relationship_id=rel_id,
        conflict_category=cat,
        is_conflict=finding["is_conflict"],
        severity=finding["severity"],
        involved_evidence_ids=finding["involved_evidence_ids"],
        involved_claim_ids=finding["involved_claim_ids"],
        detection_method=DETECTION_METHOD,
        model_or_rule_version=config.detector_version,
        supporting_observations=finding["supporting_observations"],
        contradicting_observations=finding["contradicting_observations"],
        decision_state=finding["decision_state"],
        suppression_reasons=finding["suppression_reasons"],
        observed_values=finding["observed_values"],
        expected_conditions=finding["expected_conditions"],
        supporting_claim_ids=finding["supporting_claim_ids"],
        contradicting_claim_ids=finding["contradicting_claim_ids"],
        human_review_required=finding["human_review_required"],
        is_current=True,
        superseded_by_assessment_id=None,
        evaluation_history=[
            {
                "detector_version": config.detector_version,
                "evaluated_at": _utc_now_iso(),
                "decision_state": finding["decision_state"],
                "severity": finding["severity"],
                "detection_rule": finding["detection_rule"],
            }
        ],
        temporal_delta_seconds=finding["temporal_delta_seconds"],
        combined_uncertainty_seconds=finding["combined_uncertainty_seconds"],
        semantic_contradiction_score=finding["semantic_contradiction_score"],
        retrieval_similarity_score=finding["retrieval_similarity_score"],
        uncertainty_and_limitations=finding["uncertainty_and_limitations"],
        reasoning_trace=finding["reasoning_trace"],
        assessment_status=finding["assessment_status"],
    )
    db.add(new_row)
    db.flush()

    for old_row in existing_rows:
        old_row.is_current = False
        old_row.superseded_by_assessment_id = new_row.id
        counters["superseded_historical_assessments"] += 1

    return new_row


def analyze_case_conflicts(
    db: Session,
    case_id: int,
    relationship_ids: Optional[List[int]] = None,
    config: Optional[ConflictDetectionConfig] = None,
) -> Dict[str, Any]:
    """Run deterministic cross-modal conflict analysis strictly scoped to one case."""
    cfg = config or ConflictDetectionConfig()
    ctx = _load_case_context(db, case_id)

    target_rels = ctx.all_relationships
    if relationship_ids is not None:
        req_set = set(relationship_ids)
        found_ids = {r.id for r in target_rels if r.id in req_set}
        missing = sorted(req_set - found_ids)
        if missing:
            raise LookupError(
                f"Relationship ID(s) {missing} not found in case {case_id}."
            )
        target_rels = [r for r in target_rels if r.id in req_set]

    counters = {
        "evaluated_relationships_count": 0,
        "skipped_ineligible_relationships_count": 0,
        "preserved_existing_decisions": 0,
        "preserved_analyst_decisions": 0,
        "superseded_historical_assessments": 0,
    }
    persisted: List[ConflictAssessment] = []
    covered_claim_ids: Set[int] = set()

    for rel in target_rels:
        eligible, _reason = _is_relationship_eligible(rel, ctx)
        if not eligible:
            counters["skipped_ineligible_relationships_count"] += 1
            continue

        counters["evaluated_relationships_count"] += 1
        claim_a = ctx.claims_by_id[rel.source_claim_id]
        claim_b = ctx.claims_by_id[rel.target_claim_id]
        covered_claim_ids.add(claim_a.id)
        covered_claim_ids.add(claim_b.id)

        rel_findings: List[Dict[str, Any]] = []
        for detector in (
            temporal_conflict_detector,
            semantic_conflict_detector,
            provenance_conflict_detector,
            cross_modal_conflict_detector,
        ):
            res = detector(claim_a, claim_b, rel, ctx, cfg)
            if res is not None:
                rel_findings.append(res)

        if cfg.include_corroboration_checks:
            corr = corroboration_assessment(rel, [claim_a, claim_b], rel_findings, ctx)
            if corr is not None:
                rel_findings.append(corr)

        for finding in rel_findings:
            persisted.append(_persist_finding(db, case_id, finding, cfg, counters))

    # Case-level single-source corroboration gap check (only on full-case runs when isolated claims exist)
    if cfg.include_corroboration_checks and relationship_ids is None:
        active_claims = [
            c
            for c in sorted(ctx.claims_by_id.values(), key=lambda x: x.id)
            if not c.is_superseded
            and c.superseded_by_claim_id is None
            and c.verification_status != "REJECTED"
            and c.id not in covered_claim_ids
        ]
        if active_claims:
            distinct_ev_ids = {c.evidence_id for c in active_claims}
            if len(distinct_ev_ids) == 1:
                corr = corroboration_assessment(None, active_claims, [], ctx)
                if corr is not None:
                    persisted.append(_persist_finding(db, case_id, corr, cfg, counters))

    db.commit()
    for row in persisted:
        db.refresh(row)

    state_counts = {
        "DETECTED": 0,
        "REQUIRES_REVIEW": 0,
        "SUPPRESSED": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }
    for row in persisted:
        if row.decision_state in state_counts:
            state_counts[row.decision_state] += 1

    return {
        "case_id": case_id,
        "evaluated_relationships_count": counters["evaluated_relationships_count"],
        "skipped_ineligible_relationships_count": counters["skipped_ineligible_relationships_count"],
        "detected_count": state_counts["DETECTED"],
        "requires_review_count": state_counts["REQUIRES_REVIEW"],
        "suppressed_count": state_counts["SUPPRESSED"],
        "insufficient_information_count": state_counts["INSUFFICIENT_INFORMATION"],
        "preserved_existing_decisions": counters["preserved_existing_decisions"],
        "preserved_analyst_decisions": counters["preserved_analyst_decisions"],
        "superseded_historical_assessments": counters["superseded_historical_assessments"],
        "detection_method": DETECTION_METHOD,
        "detector_version": cfg.detector_version,
        "assessments": persisted,
    }


def list_case_conflicts(
    db: Session,
    case_id: int,
    *,
    relationship_id: Optional[int] = None,
    conflict_category: Optional[str] = None,
    decision_state: Optional[str] = None,
    severity: Optional[str] = None,
    assessment_status: Optional[str] = None,
    include_suppressed: bool = True,
    include_historical: bool = False,
    skip: int = 0,
    limit: int = 50,
) -> Dict[str, Any]:
    """List conflict assessments strictly scoped to case_id with deterministic ordering."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    if conflict_category is not None and conflict_category not in CONFLICT_CATEGORIES:
        raise ValueError(f"Invalid conflict_category '{conflict_category}'.")
    if decision_state is not None and decision_state not in CONFLICT_DECISION_STATES:
        raise ValueError(f"Invalid decision_state '{decision_state}'.")
    if severity is not None and severity not in CONFLICT_SEVERITIES:
        raise ValueError(f"Invalid severity '{severity}'.")
    if assessment_status is not None and assessment_status not in ASSESSMENT_STATUSES:
        raise ValueError(f"Invalid assessment_status '{assessment_status}'.")

    q = db.query(ConflictAssessment).filter(ConflictAssessment.case_id == case_id)
    if not include_historical:
        q = q.filter(ConflictAssessment.is_current.is_(True))
    if not include_suppressed:
        q = q.filter(ConflictAssessment.decision_state.in_(("DETECTED", "REQUIRES_REVIEW")))
    if relationship_id is not None:
        q = q.filter(ConflictAssessment.relationship_id == relationship_id)
    if conflict_category is not None:
        q = q.filter(ConflictAssessment.conflict_category == conflict_category)
    if decision_state is not None:
        q = q.filter(ConflictAssessment.decision_state == decision_state)
    if severity is not None:
        q = q.filter(ConflictAssessment.severity == severity)
    if assessment_status is not None:
        q = q.filter(ConflictAssessment.assessment_status == assessment_status)

    decision_rank = sql_case(
        (ConflictAssessment.decision_state == "DETECTED", 0),
        (ConflictAssessment.decision_state == "REQUIRES_REVIEW", 1),
        (ConflictAssessment.decision_state == "INSUFFICIENT_INFORMATION", 2),
        else_=3,
    )
    severity_rank = sql_case(
        (ConflictAssessment.severity == "CRITICAL", 0),
        (ConflictAssessment.severity == "HIGH", 1),
        (ConflictAssessment.severity == "MEDIUM", 2),
        (ConflictAssessment.severity == "LOW", 3),
        else_=4,
    )

    total = q.count()
    items = (
        q.order_by(decision_rank.asc(), severity_rank.asc(), ConflictAssessment.id.asc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    current_rows = (
        db.query(ConflictAssessment.decision_state, ConflictAssessment.assessment_status)
        .filter(
            ConflictAssessment.case_id == case_id,
            ConflictAssessment.is_current.is_(True),
        )
        .all()
    )
    summary = {
        "total_current": len(current_rows),
        "detected_count": sum(1 for ds, _ in current_rows if ds == "DETECTED"),
        "requires_review_count": sum(1 for ds, _ in current_rows if ds == "REQUIRES_REVIEW"),
        "suppressed_count": sum(1 for ds, _ in current_rows if ds == "SUPPRESSED"),
        "insufficient_information_count": sum(
            1 for ds, _ in current_rows if ds == "INSUFFICIENT_INFORMATION"
        ),
        "open_count": sum(1 for _, st in current_rows if st == "OPEN"),
        "accepted_count": sum(1 for _, st in current_rows if st == "ACCEPTED"),
        "rejected_count": sum(1 for _, st in current_rows if st == "REJECTED"),
        "deferred_count": sum(1 for _, st in current_rows if st == "DEFERRED"),
        "inconclusive_count": sum(1 for _, st in current_rows if st == "INCONCLUSIVE"),
    }

    return {
        "case_id": case_id,
        "total": total,
        "skip": skip,
        "limit": limit,
        "summary": summary,
        "items": items,
    }


def get_case_conflict_detail(
    db: Session,
    case_id: int,
    conflict_id: int,
) -> Tuple[ConflictAssessment, Optional[EvidenceRelationship]]:
    """Retrieve a single ConflictAssessment and optional linked EvidenceRelationship scoped to case_id."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    assessment = (
        db.query(ConflictAssessment)
        .filter(ConflictAssessment.id == conflict_id, ConflictAssessment.case_id == case_id)
        .first()
    )
    if not assessment:
        raise LookupError(f"Conflict Assessment ID {conflict_id} not found in case {case_id}.")

    rel = None
    if assessment.relationship_id is not None:
        rel = (
            db.query(EvidenceRelationship)
            .filter(
                EvidenceRelationship.id == assessment.relationship_id,
                EvidenceRelationship.case_id == case_id,
            )
            .first()
        )
    return assessment, rel


def get_case_conflict_enriched_detail(
    db: Session,
    case_id: int,
    conflict_id: int,
) -> Dict[str, Any]:
    """Retrieve ConflictAssessment enriched with involved claims, evidence/provenance, and timestamps."""
    assessment, rel = get_case_conflict_detail(db=db, case_id=case_id, conflict_id=conflict_id)

    claim_ids: Set[int] = set(assessment.involved_claim_ids or [])
    if rel is not None:
        claim_ids.add(rel.source_claim_id)
        claim_ids.add(rel.target_claim_id)

    claims = (
        db.query(EvidenceClaim)
        .filter(EvidenceClaim.case_id == case_id, EvidenceClaim.id.in_(sorted(claim_ids)))
        .order_by(EvidenceClaim.id.asc())
        .all()
        if claim_ids
        else []
    )

    ev_ids: Set[int] = set(assessment.involved_evidence_ids or []) | {c.evidence_id for c in claims}
    if rel is not None:
        ev_ids.add(rel.evidence_a_id)
        ev_ids.add(rel.evidence_b_id)

    evidences = (
        db.query(Evidence)
        .filter(Evidence.case_id == case_id, Evidence.id.in_(sorted(ev_ids)))
        .order_by(Evidence.id.asc())
        .all()
        if ev_ids
        else []
    )
    provs = (
        db.query(Provenance).filter(Provenance.evidence_id.in_(sorted(ev_ids))).all()
        if ev_ids
        else []
    )
    prov_by_ev = {p.evidence_id: p for p in provs}
    ev_name_map = {e.id: e.original_filename for e in evidences}

    obs_ids = {c.temporal_observation_id for c in claims if c.temporal_observation_id is not None}
    obs_list = (
        db.query(TemporalObservation)
        .filter(
            TemporalObservation.case_id == case_id,
            (
                TemporalObservation.id.in_(sorted(obs_ids))
                if obs_ids
                else TemporalObservation.evidence_id.in_(sorted(ev_ids))
            ),
        )
        .order_by(TemporalObservation.id.asc())
        .all()
        if (obs_ids or ev_ids)
        else []
    )

    serialized_claims = [
        {
            "id": c.id,
            "evidence_id": c.evidence_id,
            "original_filename": ev_name_map.get(c.evidence_id),
            "claim_origin": c.claim_origin,
            "modality": c.modality,
            "claim_type": c.claim_type,
            "claim_text": c.claim_text,
            "subject": c.subject,
            "predicate": c.predicate,
            "object_value": c.object_value,
            "polarity": c.polarity,
            "event_reference": c.event_reference,
            "extraction_method": c.extraction_method,
            "extractor_version": c.extractor_version,
            "extraction_confidence": c.extraction_confidence,
            "analyst_assessed_reliability": c.analyst_assessed_reliability,
            "verification_status": c.verification_status,
            "investigator_attribution": c.investigator_attribution,
            "is_superseded": bool(c.is_superseded),
            "temporal_observation_id": c.temporal_observation_id,
        }
        for c in claims
    ]

    serialized_ev = []
    for e in evidences:
        p = prov_by_ev.get(e.id)
        serialized_ev.append(
            {
                "id": e.id,
                "original_filename": e.original_filename,
                "file_type": e.file_type,
                "source_device": e.source_device,
                "sha256_hash": e.sha256_hash,
                "uploaded_at": as_utc(e.uploaded_at).isoformat() if e.uploaded_at else None,
                "provenance": {
                    "acquisition_method": p.acquisition_method,
                    "acquisition_timestamp": as_utc(p.acquisition_timestamp).isoformat()
                    if p.acquisition_timestamp
                    else None,
                    "integrity_status": p.integrity_status,
                    "source_description": p.source_description,
                    "transformation_history": list(p.transformation_history or []),
                }
                if p
                else None,
            }
        )

    serialized_obs = [
        {
            "id": o.id,
            "evidence_id": o.evidence_id,
            "timestamp_raw": o.timestamp_raw,
            "timestamp_type": o.timestamp_type,
            "source_field": o.source_field,
            "timezone_status": o.timezone_status,
            "timestamp_utc": as_utc(o.timestamp_utc).isoformat() if o.timestamp_utc else None,
            "aligned_timestamp_utc": as_utc(o.aligned_timestamp_utc).isoformat()
            if o.aligned_timestamp_utc
            else None,
            "alignment_status": o.alignment_status,
            "uncertainty_seconds": o.uncertainty_seconds,
            "clock_offset_seconds": o.clock_offset_seconds,
        }
        for o in obs_list
    ]

    return {
        "assessment": assessment,
        "relationship": rel,
        "involved_claims": serialized_claims,
        "involved_evidence": serialized_ev,
        "temporal_observations": serialized_obs,
    }


def review_case_conflict(
    db: Session,
    case_id: int,
    conflict_id: int,
    *,
    review_decision: str,
    reviewer_attribution: str,
    reviewer_notes: str,
) -> Dict[str, Any]:
    """Perform an audited analyst review state transition on a current case-scoped ConflictAssessment."""
    allowed_decisions = ("ACCEPTED", "REJECTED", "DEFERRED", "INCONCLUSIVE")
    if review_decision not in allowed_decisions:
        raise ValueError(
            f"Invalid review_decision '{review_decision}'. Allowed: {allowed_decisions}."
        )

    clean_attr = (reviewer_attribution or "").strip()
    clean_notes = (reviewer_notes or "").strip()
    if len(clean_attr) < 2:
        raise ValueError("reviewer_attribution must be at least 2 non-whitespace characters.")
    if not clean_notes:
        raise ValueError("reviewer_notes must not be empty.")

    assessment, _ = get_case_conflict_detail(db=db, case_id=case_id, conflict_id=conflict_id)

    if not assessment.is_current or assessment.superseded_by_assessment_id is not None:
        raise ValueError(
            "Cannot review a superseded historical conflict assessment; review the active current assessment."
        )

    if review_decision == "ACCEPTED" and (
        assessment.conflict_category == "INSUFFICIENT_CORROBORATION"
        or assessment.decision_state in ("SUPPRESSED", "INSUFFICIENT_INFORMATION")
        or not assessment.is_conflict
    ):
        raise ValueError(
            "Cannot accept a suppressed or insufficient-information finding as a confirmed conflict; "
            "choose REJECTED, DEFERRED, or INCONCLUSIVE."
        )

    prev_status = assessment.assessment_status
    reviewed_at = _utc_now_iso()
    review_entry = {
        "review_id": uuid.uuid4().hex,
        "decision": review_decision,
        "reviewer_attribution": clean_attr,
        "attribution_authenticated": False,
        "previous_assessment_status": prev_status,
        "new_assessment_status": review_decision,
        "reviewer_notes": clean_notes,
        "reviewed_at": reviewed_at,
    }

    try:
        assessment.assessment_status = review_decision
        assessment.reviewer_decision = review_decision
        assessment.reviewer_notes = clean_notes
        assessment.human_review_required = review_decision in ("DEFERRED", "INCONCLUSIVE")
        assessment.review_history = [*list(assessment.review_history or []), review_entry]
        db.commit()
        db.refresh(assessment)
    except Exception:
        db.rollback()
        raise

    return {
        "assessment": assessment,
        "previous_assessment_status": prev_status,
        "new_assessment_status": assessment.assessment_status,
        "review_entry": review_entry,
        "attribution_authenticated": False,
    }


def get_case_workflow_summary(db: Session, case_id: int) -> Dict[str, int]:
    """Compute persisted per-stage item counts across the 12-stage investigation pipeline for one case."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    evidence_count = (
        db.query(func.count(Evidence.id)).filter(Evidence.case_id == case_id).scalar() or 0
    )
    verified_provenance_count = (
        db.query(func.count(Provenance.id))
        .join(Evidence, Evidence.id == Provenance.evidence_id)
        .filter(Evidence.case_id == case_id, Provenance.integrity_status == "verified")
        .scalar()
        or 0
    )
    extracted_features_count = (
        db.query(func.count(ExtractedFeature.id))
        .join(Evidence, Evidence.id == ExtractedFeature.evidence_id)
        .filter(
            Evidence.case_id == case_id,
            ExtractedFeature.extraction_status.in_(("completed", "partial")),
        )
        .scalar()
        or 0
    )
    text_embeddings_count = (
        db.query(func.count(func.distinct(EvidenceEmbedding.evidence_id)))
        .join(Evidence, Evidence.id == EvidenceEmbedding.evidence_id)
        .filter(
            Evidence.case_id == case_id,
            EvidenceEmbedding.modality != "image",
            EvidenceEmbedding.processing_status == "completed",
        )
        .scalar()
        or 0
    )
    image_embeddings_count = (
        db.query(func.count(func.distinct(EvidenceEmbedding.evidence_id)))
        .join(Evidence, Evidence.id == EvidenceEmbedding.evidence_id)
        .filter(
            Evidence.case_id == case_id,
            EvidenceEmbedding.modality == "image",
            EvidenceEmbedding.processing_status == "completed",
        )
        .scalar()
        or 0
    )
    temporal_observations_count = (
        db.query(func.count(TemporalObservation.id))
        .filter(TemporalObservation.case_id == case_id)
        .scalar()
        or 0
    )
    aligned_temporal_count = (
        db.query(func.count(TemporalObservation.id))
        .filter(
            TemporalObservation.case_id == case_id,
            TemporalObservation.alignment_status.in_(("ALIGNED", "NORMALIZED", "PARTIALLY_ALIGNED")),
        )
        .scalar()
        or 0
    )
    claims_count = (
        db.query(func.count(EvidenceClaim.id))
        .filter(EvidenceClaim.case_id == case_id, EvidenceClaim.is_superseded.is_(False))
        .scalar()
        or 0
    )
    candidates_count = (
        db.query(func.count(RelationshipCandidate.id))
        .filter(RelationshipCandidate.case_id == case_id)
        .scalar()
        or 0
    )
    verified_relationships_count = (
        db.query(func.count(EvidenceRelationship.id))
        .filter(
            EvidenceRelationship.case_id == case_id,
            EvidenceRelationship.link_status == "RELATED",
            EvidenceRelationship.review_status != "REJECTED",
        )
        .scalar()
        or 0
    )

    conflict_rows = (
        db.query(ConflictAssessment.decision_state, ConflictAssessment.assessment_status)
        .filter(ConflictAssessment.case_id == case_id, ConflictAssessment.is_current.is_(True))
        .all()
    )

    return {
        "case_id": case_id,
        "evidence_count": int(evidence_count),
        "verified_provenance_count": int(verified_provenance_count),
        "extracted_features_count": int(extracted_features_count),
        "text_embeddings_count": int(text_embeddings_count),
        "image_embeddings_count": int(image_embeddings_count),
        "temporal_observations_count": int(temporal_observations_count),
        "aligned_temporal_count": int(aligned_temporal_count),
        "claims_count": int(claims_count),
        "candidates_count": int(candidates_count),
        "verified_relationships_count": int(verified_relationships_count),
        "conflicts_total_count": len(conflict_rows),
        "conflicts_detected_count": sum(1 for ds, _ in conflict_rows if ds == "DETECTED"),
        "conflicts_requires_review_count": sum(
            1 for ds, _ in conflict_rows if ds == "REQUIRES_REVIEW"
        ),
        "conflicts_suppressed_count": sum(1 for ds, _ in conflict_rows if ds == "SUPPRESSED"),
        "conflicts_insufficient_count": sum(
            1 for ds, _ in conflict_rows if ds == "INSUFFICIENT_INFORMATION"
        ),
        "conflicts_reviewed_count": sum(
            1 for _, st in conflict_rows if st in _ANALYST_PRESERVED_STATUSES
        ),
    }
