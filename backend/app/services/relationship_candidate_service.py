"""Case-isolated, deterministic candidate generation for EvidenceClaim relationships (Milestone 2E.2.1).

This service implements a retrieval and screening stage ONLY. It identifies claim pairs
within a single investigation case that warrant downstream relationship verification, without
automatically creating verified EvidenceRelationship or ConflictAssessment records, and without
modifying original evidence, historical claims, extraction confidence, or analyst reliability.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
import numpy as np
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.conflict import (
    CANDIDATE_CATEGORIES,
    CANDIDATE_STATUSES,
    EvidenceClaim,
    RelationshipCandidate,
)
from app.models.evidence import Evidence
from app.models.evidence_embedding import EvidenceEmbedding
from app.models.temporal import TemporalObservation
from app.services.embedding_service import (
    DEFAULT_EMBEDDING_DIM,
    DEFAULT_MODEL_NAME,
    DEFAULT_MODEL_REVISION,
)
from app.services.image_embedding_service import (
    DEFAULT_CLIP_EMBEDDING_DIM,
    DEFAULT_CLIP_MODEL_NAME,
    DEFAULT_CLIP_MODEL_REVISION,
)
from app.services.temporal.timezone_normalizer import as_utc

logger = logging.getLogger(__name__)

CANDIDATE_GENERATION_METHOD = "deterministic_multimodal_candidate_screening"
CANDIDATE_GENERATOR_VERSION = "rel_candidate_v1.0.0"

_UNRELIABLE_TIMEZONE_STATUSES = frozenset(
    {"UNKNOWN", "AMBIGUOUS_LOCAL", "NONEXISTENT_LOCAL", "INVALID"}
)
_UNRELIABLE_ALIGNMENT_STATUSES = frozenset(
    {"TIMEZONE_UNKNOWN", "INVALID_TIMESTAMP", "REVIEW_REQUIRED", "INSUFFICIENT_ANCHORS", "UNPROCESSED"}
)
_UNRELIABLE_PRECISIONS = frozenset(
    {"YEAR_ONLY", "MONTH_ONLY", "MISSING_YEAR", "TIME_ONLY", "UNKNOWN"}
)

_EVENT_TIMESTAMP_TYPES = frozenset(
    {"capture_time", "gps_time", "event_time", "document_inline_time", "manual_temporal_bound"}
)
_LIFECYCLE_TIMESTAMP_TYPES = frozenset(
    {"digitized_time", "modify_time", "document_creation", "document_modification", "created_time", "modified_time"}
)
_CONTENT_TEXT_MODALITIES = frozenset(
    {"document_metadata", "document", "log_record", "log", "manual", "temporal_observation", "image_metadata"}
)
_VISUAL_CLAIM_MODALITIES = frozenset(
    {"image_visual", "image_metadata", "image", "manual", "temporal_observation"}
)
_LOCAL_SYNTHETIC_EVENT_PREFIXES = ("log:", "temporal_obs:")


@dataclass
class CandidateGenerationConfig:
    """Configurable bounds and thresholds for deterministic candidate generation."""

    include_superseded: bool = False
    include_same_evidence: bool = True
    include_shared_entity: bool = True
    include_text_similarity: bool = True
    include_visual_similarity: bool = True
    include_temporal_proximity: bool = True
    text_similarity_threshold: float = 0.55
    visual_similarity_threshold: float = 0.65
    temporal_window_seconds: float = 3600.0
    text_model_name: str = DEFAULT_MODEL_NAME
    text_model_version: str = DEFAULT_MODEL_REVISION
    visual_model_name: str = DEFAULT_CLIP_MODEL_NAME
    visual_model_version: str = DEFAULT_CLIP_MODEL_REVISION
    top_k_per_signal: int = 50
    max_candidates: int = 200
    max_same_evidence_pairs_per_evidence: int = 100
    max_entity_bucket_size: int = 50
    max_claim_pairs_per_evidence_pair: int = 16


@dataclass
class _PairAccumulator:
    """Mutable accumulator keyed by canonical unordered claim pair (a_id < b_id)."""

    case_id: int
    claim_a: EvidenceClaim
    claim_b: EvidenceClaim
    signals: Set[str] = field(default_factory=set)
    signal_details: Dict[str, Any] = field(default_factory=dict)
    similarity_scores: Dict[str, Any] = field(default_factory=dict)
    temporal_compatibility: Dict[str, Any] = field(default_factory=dict)
    limitations: List[str] = field(default_factory=list)
    _seen_limitations: Set[str] = field(default_factory=set)

    def add_limitation(self, msg: str) -> None:
        if msg and msg not in self._seen_limitations:
            self._seen_limitations.add(msg)
            self.limitations.append(msg)


@dataclass
class _TemporalInterval:
    """Resolved non-ambiguous UTC interval derived from a claim and its TemporalObservation."""

    claim: EvidenceClaim
    start_utc: datetime
    end_utc: datetime
    mid_utc: datetime
    uncertainty_seconds: float
    timestamp_type: str


def _validate_case_or_lookup(db: Session, case_id: int) -> Case:
    if case_id is None or isinstance(case_id, bool) or not isinstance(case_id, int):
        raise ValueError("A valid integer case_id is mandatory.")
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")
    return case


def _normalize_token(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip().split()).casefold()
    if len(cleaned) < 2:
        return None
    return cleaned


def _extract_claim_entity_tokens(
    claim: EvidenceClaim,
    evidence: Evidence,
) -> Tuple[Set[str], Optional[str]]:
    """Extract normalized shared entity tokens and non-local event references for indexing."""
    own_filename = _normalize_token(evidence.original_filename)
    tokens: Set[str] = set()

    for item in claim.entities_json or []:
        norm = _normalize_token(str(item) if item is not None else None)
        if not norm:
            continue
        # Avoid matching unrelated evidence files solely because they share an upload filename
        if own_filename and norm == own_filename and claim.claim_origin == "machine_extracted":
            continue
        tokens.add(norm)

    subj_norm = _normalize_token(claim.subject)
    if subj_norm and not (own_filename and subj_norm == own_filename and claim.claim_origin == "machine_extracted"):
        tokens.add(subj_norm)

    ev_ref_norm = _normalize_token(claim.event_reference)
    if ev_ref_norm and ev_ref_norm.startswith(_LOCAL_SYNTHETIC_EVENT_PREFIXES):
        ev_ref_norm = None

    return tokens, ev_ref_norm


def _get_or_create_pair(
    pairs: Dict[Tuple[int, int], _PairAccumulator],
    case_id: int,
    claim_x: EvidenceClaim,
    claim_y: EvidenceClaim,
) -> Optional[_PairAccumulator]:
    """Return canonical unordered pair accumulator (a_id < b_id), enforcing strict case isolation."""
    if claim_x.case_id != case_id or claim_y.case_id != case_id:
        raise RuntimeError(
            f"Cross-case claim rejected during candidate screening: expected case_id={case_id}, "
            f"got ({claim_x.case_id}, {claim_y.case_id})."
        )
    if claim_x.id == claim_y.id:
        return None

    claim_a, claim_b = (claim_x, claim_y) if claim_x.id < claim_y.id else (claim_y, claim_x)
    key = (claim_a.id, claim_b.id)
    acc = pairs.get(key)
    if acc is None:
        acc = _PairAccumulator(case_id=case_id, claim_a=claim_a, claim_b=claim_b)
        if claim_a.verification_status == "UNVERIFIED" or claim_b.verification_status == "UNVERIFIED":
            acc.add_limitation(
                "One or both claims remain UNVERIFIED; candidate screening does not verify claim truth."
            )
        if claim_a.is_superseded or claim_b.is_superseded:
            acc.add_limitation(
                "One or both claims in this pair are marked superseded."
            )
        pairs[key] = acc
    return acc


def _collect_same_evidence_candidates(
    case_id: int,
    claims: List[EvidenceClaim],
    ev_by_id: Dict[int, Evidence],
    cfg: CandidateGenerationConfig,
    pairs: Dict[Tuple[int, int], _PairAccumulator],
    run_limitations: List[str],
) -> None:
    """Generate bounded intra-evidence claim pairs prioritizing cross-origin/cross-modality context."""
    by_ev: Dict[int, List[EvidenceClaim]] = {}
    for c in claims:
        by_ev.setdefault(c.evidence_id, []).append(c)

    for ev_id in sorted(by_ev):
        ev_claims = by_ev[ev_id]
        if len(ev_claims) < 2:
            continue
        ev = ev_by_id[ev_id]

        # Prioritize heterogeneous pairs (manual vs machine, cross-modality) before homogeneous pairs
        ranked_local: List[Tuple[int, int, EvidenceClaim, EvidenceClaim]] = []
        n = len(ev_claims)
        for i in range(n):
            ca = ev_claims[i]
            for j in range(i + 1, n):
                cb = ev_claims[j]
                hetero_score = 0
                if ca.claim_origin != cb.claim_origin:
                    hetero_score += 2
                if ca.modality != cb.modality:
                    hetero_score += 1
                if ca.claim_type != cb.claim_type:
                    hetero_score += 1
                ranked_local.append((-hetero_score, ca.id, ca, cb))

        ranked_local.sort(key=lambda t: (t[0], t[2].id, t[3].id))
        cap = cfg.max_same_evidence_pairs_per_evidence
        if len(ranked_local) > cap:
            run_limitations.append(
                f"Evidence ID {ev_id} had {len(ranked_local)} intra-evidence pairs; "
                f"capped deterministically at {cap}."
            )

        for _, _, ca, cb in ranked_local[:cap]:
            acc = _get_or_create_pair(pairs, case_id, ca, cb)
            if acc is None:
                continue
            acc.signals.add("SAME_EVIDENCE")
            acc.signal_details["same_evidence"] = {
                "evidence_id": ev_id,
                "original_filename": ev.original_filename,
                "cross_origin": ca.claim_origin != cb.claim_origin,
                "cross_modality": ca.modality != cb.modality,
            }
            acc.add_limitation(
                "Claims originate from the same evidence artifact; shared source does not independently corroborate fact."
            )


def _collect_shared_entity_candidates(
    case_id: int,
    claims: List[EvidenceClaim],
    ev_by_id: Dict[int, Evidence],
    cfg: CandidateGenerationConfig,
    pairs: Dict[Tuple[int, int], _PairAccumulator],
    run_limitations: List[str],
) -> None:
    """Use an inverted index over normalized entities and event references to link claims."""
    entity_index: Dict[str, List[EvidenceClaim]] = {}
    event_index: Dict[str, List[EvidenceClaim]] = {}

    for c in claims:
        ev = ev_by_id[c.evidence_id]
        tokens, ev_ref = _extract_claim_entity_tokens(c, ev)
        for tok in tokens:
            entity_index.setdefault(tok, []).append(c)
        if ev_ref:
            event_index.setdefault(ev_ref, []).append(c)

    for tok in sorted(entity_index):
        bucket = entity_index[tok]
        if len(bucket) < 2:
            continue
        if len(bucket) > cfg.max_entity_bucket_size:
            run_limitations.append(
                f"Shared entity token '{tok}' matched {len(bucket)} claims "
                f"(exceeds max_entity_bucket_size={cfg.max_entity_bucket_size}); truncated."
            )
            bucket = bucket[: cfg.max_entity_bucket_size]

        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                acc = _get_or_create_pair(pairs, case_id, bucket[i], bucket[j])
                if acc is None:
                    continue
                acc.signals.add("SHARED_ENTITY")
                ent_info = acc.signal_details.setdefault(
                    "shared_entity",
                    {"matched_entities": [], "matched_event_references": [], "cross_evidence": False},
                )
                if tok not in ent_info["matched_entities"]:
                    ent_info["matched_entities"].append(tok)
                if bucket[i].evidence_id != bucket[j].evidence_id:
                    ent_info["cross_evidence"] = True
                acc.add_limitation(
                    "Shared entity identifier does not prove identical real-world identity or causal relation without analyst review."
                )

    for ev_ref in sorted(event_index):
        bucket = event_index[ev_ref]
        if len(bucket) < 2:
            continue
        if len(bucket) > cfg.max_entity_bucket_size:
            bucket = bucket[: cfg.max_entity_bucket_size]

        for i in range(len(bucket)):
            for j in range(i + 1, len(bucket)):
                acc = _get_or_create_pair(pairs, case_id, bucket[i], bucket[j])
                if acc is None:
                    continue
                acc.signals.add("SHARED_ENTITY")
                ent_info = acc.signal_details.setdefault(
                    "shared_entity",
                    {"matched_entities": [], "matched_event_references": [], "cross_evidence": False},
                )
                if ev_ref not in ent_info["matched_event_references"]:
                    ent_info["matched_event_references"].append(ev_ref)
                if bucket[i].evidence_id != bucket[j].evidence_id:
                    ent_info["cross_evidence"] = True


def _select_representative_claims(
    claims_for_ev: List[EvidenceClaim],
    preferred_modalities: frozenset,
    limit: int,
) -> List[EvidenceClaim]:
    """Select active claims for an evidence item, preferring domain-relevant modalities over custody boilerplate."""
    preferred = [
        c
        for c in claims_for_ev
        if c.modality in preferred_modalities and c.claim_type not in ("integrity_check", "provenance_record")
    ]
    if preferred:
        return preferred[:limit]
    non_integrity = [c for c in claims_for_ev if c.claim_type != "integrity_check"]
    if non_integrity:
        return non_integrity[:limit]
    return claims_for_ev[:limit]


def _validate_normalized_vector(emb: EvidenceEmbedding, expected_dim: int) -> Optional[np.ndarray]:
    """Decode and validate an L2-normalizable float32 embedding matching declared dimension."""
    if emb.embedding_dimension != expected_dim:
        return None
    vec = emb.vector
    if vec.ndim != 1 or vec.shape[0] != expected_dim:
        return None
    if not np.all(np.isfinite(vec)):
        return None
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return None
    return (vec / norm).astype(np.float32)


def _compute_batched_top_evidence_pairs(
    vectors: List[np.ndarray],
    rows: List[EvidenceEmbedding],
    threshold: float,
    top_k: int,
    block_size: int = 128,
) -> List[Tuple[float, int, int, int, int]]:
    """Compute top cross-evidence cosine similarity pairs in memory-bounded blocks."""
    if len(vectors) < 2:
        return []

    mat = np.vstack(vectors).astype(np.float32)
    n = mat.shape[0]
    best_by_ev_pair: Dict[Tuple[int, int], Tuple[float, int, int]] = {}

    for start in range(0, n, block_size):
        end = min(start + block_size, n)
        sim_block = mat[start:end] @ mat.T  # shape (block, n)
        rows_idx, cols_idx = np.where(sim_block >= threshold)
        for r_off, c_idx in zip(rows_idx.tolist(), cols_idx.tolist()):
            i = start + r_off
            if c_idx <= i:
                continue
            ev_i = rows[i].evidence_id
            ev_j = rows[c_idx].evidence_id
            if ev_i == ev_j:
                continue
            pair_key = (ev_i, ev_j) if ev_i < ev_j else (ev_j, ev_i)
            score = float(min(1.0, max(-1.0, sim_block[r_off, c_idx])))
            prev = best_by_ev_pair.get(pair_key)
            if prev is None or score > prev[0]:
                ch_a = rows[i].chunk_index if ev_i < ev_j else rows[c_idx].chunk_index
                ch_b = rows[c_idx].chunk_index if ev_i < ev_j else rows[i].chunk_index
                best_by_ev_pair[pair_key] = (score, ch_a, ch_b)

    ranked = [
        (score, ev_a, ev_b, ch_a, ch_b)
        for (ev_a, ev_b), (score, ch_a, ch_b) in best_by_ev_pair.items()
    ]
    ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
    return ranked[:top_k]


def _collect_embedding_candidates(
    db: Session,
    case_id: int,
    claims_by_ev: Dict[int, List[EvidenceClaim]],
    cfg: CandidateGenerationConfig,
    pairs: Dict[Tuple[int, int], _PairAccumulator],
    run_limitations: List[str],
    telemetry: Dict[str, Any],
) -> None:
    """Retrieve case-isolated MiniLM text and CLIP visual candidate pairs strictly within compatible spaces."""
    active_ev_ids = sorted(claims_by_ev.keys())
    if len(active_ev_ids) < 2:
        return

    # 1. Text embeddings (MiniLM): strictly non-image embeddings for active case evidence
    if cfg.include_text_similarity:
        text_rows = (
            db.query(EvidenceEmbedding)
            .join(Evidence, EvidenceEmbedding.evidence_id == Evidence.id)
            .filter(
                Evidence.case_id == case_id,
                EvidenceEmbedding.evidence_id.in_(active_ev_ids),
                EvidenceEmbedding.modality != "image",
                EvidenceEmbedding.processing_status == "completed",
            )
            .order_by(EvidenceEmbedding.evidence_id.asc(), EvidenceEmbedding.chunk_index.asc())
            .all()
        )

        compat_vecs: List[np.ndarray] = []
        compat_rows: List[EvidenceEmbedding] = []
        skipped_text = 0
        expected_dim: Optional[int] = (
            DEFAULT_EMBEDDING_DIM if cfg.text_model_name == DEFAULT_MODEL_NAME else None
        )

        for emb in text_rows:
            if emb.model_name != cfg.text_model_name or emb.model_version != cfg.text_model_version:
                skipped_text += 1
                continue
            dim_target = expected_dim or emb.embedding_dimension
            vec = _validate_normalized_vector(emb, dim_target)
            if vec is None:
                skipped_text += 1
                continue
            if expected_dim is None:
                expected_dim = dim_target
            compat_vecs.append(vec)
            compat_rows.append(emb)

        telemetry["incompatible_text_embeddings_skipped"] = skipped_text
        if skipped_text > 0:
            run_limitations.append(
                f"Skipped {skipped_text} text embedding(s) with incompatible model/revision/dimension "
                f"(expected {cfg.text_model_name}@{cfg.text_model_version})."
            )

        matched_text_ev_pairs = _compute_batched_top_evidence_pairs(
            vectors=compat_vecs,
            rows=compat_rows,
            threshold=cfg.text_similarity_threshold,
            top_k=cfg.top_k_per_signal,
        )
        for score, ev_a, ev_b, ch_a, ch_b in matched_text_ev_pairs:
            claims_a = _select_representative_claims(
                claims_by_ev.get(ev_a, []), _CONTENT_TEXT_MODALITIES, cfg.max_claim_pairs_per_evidence_pair
            )
            claims_b = _select_representative_claims(
                claims_by_ev.get(ev_b, []), _CONTENT_TEXT_MODALITIES, cfg.max_claim_pairs_per_evidence_pair
            )
            emitted_for_ev_pair = 0
            for ca in claims_a:
                for cb in claims_b:
                    if emitted_for_ev_pair >= cfg.max_claim_pairs_per_evidence_pair:
                        break
                    acc = _get_or_create_pair(pairs, case_id, ca, cb)
                    if acc is None:
                        continue
                    acc.signals.add("TEXT_SIMILARITY")
                    rounded = round(score, 4)
                    acc.similarity_scores["text_cosine"] = rounded
                    acc.similarity_scores["text_model_name"] = cfg.text_model_name
                    acc.similarity_scores["text_model_version"] = cfg.text_model_version
                    acc.signal_details["text_similarity"] = {
                        "cosine_similarity": rounded,
                        "chunk_indices": [ch_a, ch_b],
                        "model_name": cfg.text_model_name,
                        "model_version": cfg.text_model_version,
                    }
                    acc.add_limitation(
                        "MiniLM cosine similarity is a geometric retrieval signal over evidence text chunks, not semantic agreement or contradiction probability."
                    )
                    emitted_for_ev_pair += 1
                if emitted_for_ev_pair >= cfg.max_claim_pairs_per_evidence_pair:
                    break

    # 2. Visual embeddings (CLIP): strictly modality == "image" (never compared with MiniLM)
    if cfg.include_visual_similarity:
        visual_rows = (
            db.query(EvidenceEmbedding)
            .join(Evidence, EvidenceEmbedding.evidence_id == Evidence.id)
            .filter(
                Evidence.case_id == case_id,
                EvidenceEmbedding.evidence_id.in_(active_ev_ids),
                EvidenceEmbedding.modality == "image",
                EvidenceEmbedding.processing_status == "completed",
            )
            .order_by(EvidenceEmbedding.evidence_id.asc(), EvidenceEmbedding.chunk_index.asc())
            .all()
        )

        compat_vis_vecs: List[np.ndarray] = []
        compat_vis_rows: List[EvidenceEmbedding] = []
        skipped_visual = 0
        expected_vis_dim: Optional[int] = (
            DEFAULT_CLIP_EMBEDDING_DIM if cfg.visual_model_name == DEFAULT_CLIP_MODEL_NAME else None
        )

        for emb in visual_rows:
            if emb.model_name != cfg.visual_model_name or emb.model_version != cfg.visual_model_version:
                skipped_visual += 1
                continue
            dim_target = expected_vis_dim or emb.embedding_dimension
            vec = _validate_normalized_vector(emb, dim_target)
            if vec is None:
                skipped_visual += 1
                continue
            if expected_vis_dim is None:
                expected_vis_dim = dim_target
            compat_vis_vecs.append(vec)
            compat_vis_rows.append(emb)

        telemetry["incompatible_visual_embeddings_skipped"] = skipped_visual
        if skipped_visual > 0:
            run_limitations.append(
                f"Skipped {skipped_visual} CLIP visual embedding(s) with incompatible model/revision/dimension "
                f"(expected {cfg.visual_model_name}@{cfg.visual_model_version})."
            )

        matched_vis_ev_pairs = _compute_batched_top_evidence_pairs(
            vectors=compat_vis_vecs,
            rows=compat_vis_rows,
            threshold=cfg.visual_similarity_threshold,
            top_k=cfg.top_k_per_signal,
        )
        for score, ev_a, ev_b, ch_a, ch_b in matched_vis_ev_pairs:
            claims_a = _select_representative_claims(
                claims_by_ev.get(ev_a, []), _VISUAL_CLAIM_MODALITIES, cfg.max_claim_pairs_per_evidence_pair
            )
            claims_b = _select_representative_claims(
                claims_by_ev.get(ev_b, []), _VISUAL_CLAIM_MODALITIES, cfg.max_claim_pairs_per_evidence_pair
            )
            emitted_for_ev_pair = 0
            for ca in claims_a:
                for cb in claims_b:
                    if emitted_for_ev_pair >= cfg.max_claim_pairs_per_evidence_pair:
                        break
                    acc = _get_or_create_pair(pairs, case_id, ca, cb)
                    if acc is None:
                        continue
                    acc.signals.add("VISUAL_SIMILARITY")
                    rounded = round(score, 4)
                    acc.similarity_scores["visual_cosine"] = rounded
                    acc.similarity_scores["visual_model_name"] = cfg.visual_model_name
                    acc.similarity_scores["visual_model_version"] = cfg.visual_model_version
                    acc.signal_details["visual_similarity"] = {
                        "cosine_similarity": rounded,
                        "chunk_indices": [ch_a, ch_b],
                        "model_name": cfg.visual_model_name,
                        "model_version": cfg.visual_model_version,
                        "source_modality": ca.modality,
                        "target_modality": cb.modality,
                    }
                    acc.add_limitation(
                        "CLIP visual cosine similarity indicates shared visual appearance only; it never proves two images share provenance or depict the same event."
                    )
                    emitted_for_ev_pair += 1
                if emitted_for_ev_pair >= cfg.max_claim_pairs_per_evidence_pair:
                    break


def _timestamp_types_compatible(type_a: str, type_b: str) -> bool:
    if type_a == type_b:
        return True
    if type_a in _EVENT_TIMESTAMP_TYPES and type_b in _EVENT_TIMESTAMP_TYPES:
        return True
    if type_a in _LIFECYCLE_TIMESTAMP_TYPES and type_b in _LIFECYCLE_TIMESTAMP_TYPES:
        return True
    return False


def _resolve_reliable_temporal_interval(
    claim: EvidenceClaim,
    obs_by_id: Dict[int, TemporalObservation],
) -> Tuple[Optional[_TemporalInterval], Optional[str]]:
    """Extract a resolved UTC interval ONLY when timezone, alignment, and precision are non-ambiguous."""
    if claim.temporal_observation_id is not None:
        obs = obs_by_id.get(claim.temporal_observation_id)
        if obs is None:
            return None, "missing_temporal_observation"
        if obs.timezone_status in _UNRELIABLE_TIMEZONE_STATUSES:
            return None, f"unreliable_timezone:{obs.timezone_status}"
        if obs.alignment_status in _UNRELIABLE_ALIGNMENT_STATUSES:
            return None, f"unreliable_alignment:{obs.alignment_status}"
        if obs.timestamp_precision in _UNRELIABLE_PRECISIONS:
            return None, f"unreliable_precision:{obs.timestamp_precision}"

        eff = as_utc(obs.aligned_timestamp_utc) or as_utc(obs.timestamp_utc)
        if eff is None:
            return None, "missing_resolved_utc"
        unc = float(obs.uncertainty_seconds) if obs.uncertainty_seconds is not None else 0.0
        delta = timedelta(seconds=max(0.0, unc))
        return (
            _TemporalInterval(
                claim=claim,
                start_utc=eff - delta,
                end_utc=eff + delta,
                mid_utc=eff,
                uncertainty_seconds=max(0.0, unc),
                timestamp_type=obs.timestamp_type or "event_time",
            ),
            None,
        )

    loc_tz_status = (claim.source_location or {}).get("timezone_status")
    loc_align_status = (claim.source_location or {}).get("alignment_status")
    if loc_tz_status in _UNRELIABLE_TIMEZONE_STATUSES or loc_align_status in _UNRELIABLE_ALIGNMENT_STATUSES:
        return None, "unreliable_source_location_temporal_status"

    t_start = as_utc(claim.temporal_start_utc)
    if t_start is None:
        return None, None
    t_end = as_utc(claim.temporal_end_utc) or t_start
    if t_end < t_start:
        t_start, t_end = t_end, t_start
    unc = float(claim.temporal_uncertainty_seconds) if claim.temporal_uncertainty_seconds is not None else 0.0
    delta = timedelta(seconds=max(0.0, unc))
    eff_start = t_start - delta
    eff_end = t_end + delta
    mid = eff_start + (eff_end - eff_start) / 2
    return (
        _TemporalInterval(
            claim=claim,
            start_utc=eff_start,
            end_utc=eff_end,
            mid_utc=mid,
            uncertainty_seconds=max(0.0, unc),
            timestamp_type=(claim.source_location or {}).get("timestamp_type") or "manual_temporal_bound",
        ),
        None,
    )


def _collect_temporal_proximity_candidates(
    db: Session,
    case_id: int,
    claims: List[EvidenceClaim],
    ev_by_id: Dict[int, Evidence],
    cfg: CandidateGenerationConfig,
    pairs: Dict[Tuple[int, int], _PairAccumulator],
    run_limitations: List[str],
    telemetry: Dict[str, Any],
) -> None:
    """Sorted sweep-line temporal proximity screening excluding unknown/ambiguous timestamps."""
    obs_ids = sorted({c.temporal_observation_id for c in claims if c.temporal_observation_id is not None})
    obs_by_id: Dict[int, TemporalObservation] = {}
    if obs_ids:
        obs_rows = (
            db.query(TemporalObservation)
            .filter(
                TemporalObservation.case_id == case_id,
                TemporalObservation.id.in_(obs_ids),
            )
            .all()
        )
        for o in obs_rows:
            if o.case_id != case_id:
                raise RuntimeError(
                    f"TemporalObservation {o.id} case mismatch: expected {case_id}, got {o.case_id}."
                )
            obs_by_id[o.id] = o

    intervals: List[_TemporalInterval] = []
    suppressed_unknown = 0
    for c in claims:
        interval, reason = _resolve_reliable_temporal_interval(c, obs_by_id)
        if interval is not None:
            intervals.append(interval)
        elif reason is not None:
            suppressed_unknown += 1

    telemetry["suppressed_unknown_temporal_claims"] = suppressed_unknown
    if suppressed_unknown > 0:
        run_limitations.append(
            f"Suppressed {suppressed_unknown} claim(s) with unknown, ambiguous, or unaligned timestamps from temporal matching."
        )

    if len(intervals) < 2:
        return

    intervals.sort(key=lambda iv: (iv.start_utc, iv.claim.id))
    token_cache: Dict[int, Tuple[Set[str], Optional[str]]] = {
        iv.claim.id: _extract_claim_entity_tokens(iv.claim, ev_by_id[iv.claim.evidence_id])
        for iv in intervals
    }
    window_delta = timedelta(seconds=max(0.0, cfg.temporal_window_seconds))
    n = len(intervals)

    for i in range(n):
        iv_a = intervals[i]
        cutoff = iv_a.end_utc + window_delta
        matches_for_i = 0
        for j in range(i + 1, n):
            iv_b = intervals[j]
            if iv_b.start_utc > cutoff:
                break
            if iv_a.claim.evidence_id == iv_b.claim.evidence_id:
                continue

            overlap = iv_b.start_utc <= iv_a.end_utc and iv_a.start_utc <= iv_b.end_utc
            edge_gap_s = 0.0 if overlap else max(0.0, (iv_b.start_utc - iv_a.end_utc).total_seconds())
            mid_delta_s = abs((iv_b.mid_utc - iv_a.mid_utc).total_seconds())
            types_compat = _timestamp_types_compatible(iv_a.timestamp_type, iv_b.timestamp_type)

            toks_a, ref_a = token_cache[iv_a.claim.id]
            toks_b, ref_b = token_cache[iv_b.claim.id]
            event_ctx_compat = bool((toks_a & toks_b) or (ref_a and ref_a == ref_b))

            acc = _get_or_create_pair(pairs, case_id, iv_a.claim, iv_b.claim)
            if acc is None:
                continue
            acc.signals.add("TEMPORAL_PROXIMITY")
            acc.temporal_compatibility = {
                "intervals_overlap": overlap,
                "edge_gap_seconds": round(edge_gap_s, 3),
                "midpoint_delta_seconds": round(mid_delta_s, 3),
                "combined_uncertainty_seconds": round(
                    iv_a.uncertainty_seconds + iv_b.uncertainty_seconds, 3
                ),
                "source_timestamp_type": iv_a.timestamp_type if acc.claim_a.id == iv_a.claim.id else iv_b.timestamp_type,
                "target_timestamp_type": iv_b.timestamp_type if acc.claim_a.id == iv_a.claim.id else iv_a.timestamp_type,
                "compatible_timestamp_types": types_compat,
                "event_context_compatible": event_ctx_compat,
                "temporal_window_seconds": cfg.temporal_window_seconds,
            }
            acc.signal_details["temporal_proximity"] = acc.temporal_compatibility
            if not types_compat:
                acc.add_limitation(
                    f"Timestamp types differ ('{iv_a.timestamp_type}' vs '{iv_b.timestamp_type}'); temporal closeness may reflect filesystem/metadata rather than event concurrency."
                )
            acc.add_limitation(
                "Temporal proximity or interval overlap does not establish that two claims describe the same event or causal sequence."
            )
            matches_for_i += 1
            if matches_for_i >= cfg.top_k_per_signal:
                break


def _classify_and_score_pair(
    acc: _PairAccumulator,
    cfg: CandidateGenerationConfig,
) -> Tuple[str, float, str]:
    """Derive deterministic candidate_category, screening priority_score, and human explanation."""
    sig_count = len(acc.signals)
    if sig_count > 1:
        category = "MULTIPLE_SIGNALS"
    else:
        category = next(iter(acc.signals))

    score = 0.0
    parts: List[str] = []
    cross_ev = acc.claim_a.evidence_id != acc.claim_b.evidence_id

    if "SAME_EVIDENCE" in acc.signals:
        score += 0.28 + (0.07 if acc.claim_a.claim_origin != acc.claim_b.claim_origin else 0.0)
        parts.append(f"both claims belong to evidence #{acc.claim_a.evidence_id}")

    if "SHARED_ENTITY" in acc.signals:
        info = acc.signal_details.get("shared_entity") or {}
        ents = info.get("matched_entities") or []
        refs = info.get("matched_event_references") or []
        score += 0.34 + (0.06 if cross_ev else 0.0)
        if ents:
            parts.append(f"shared entity token(s) [{', '.join(ents[:3])}]")
        if refs:
            parts.append(f"shared event reference [{', '.join(refs[:2])}]")

    if "TEXT_SIMILARITY" in acc.signals:
        t_sim = float(acc.similarity_scores.get("text_cosine", 0.0))
        score += 0.40 * max(0.0, min(1.0, t_sim))
        parts.append(f"MiniLM text chunk cosine similarity={t_sim:.4f}")

    if "VISUAL_SIMILARITY" in acc.signals:
        v_sim = float(acc.similarity_scores.get("visual_cosine", 0.0))
        score += 0.40 * max(0.0, min(1.0, v_sim))
        parts.append(f"CLIP visual cosine similarity={v_sim:.4f}")

    if "TEMPORAL_PROXIMITY" in acc.signals:
        tc = acc.temporal_compatibility
        overlap = bool(tc.get("intervals_overlap"))
        edge_gap = float(tc.get("edge_gap_seconds", cfg.temporal_window_seconds))
        prox = 1.0 if overlap else max(0.0, 1.0 - (edge_gap / max(1.0, cfg.temporal_window_seconds)))
        compat_bonus = 0.08 if tc.get("compatible_timestamp_types") else 0.0
        ctx_bonus = 0.06 if tc.get("event_context_compatible") else 0.0
        score += 0.25 * prox + compat_bonus + ctx_bonus
        parts.append(
            f"temporal {'overlap' if overlap else f'proximity (gap={edge_gap:.1f}s)'}"
        )

    if sig_count > 1:
        score += 0.12 * min(3, sig_count - 1)

    bounded_priority = round(max(0.0, min(1.0, score)), 4)
    explanation = (
        f"Screened candidate pair (claims #{acc.claim_a.id} and #{acc.claim_b.id} in case #{acc.case_id}) "
        f"triggered by {'; '.join(parts)}. Retrieval screening only; requires human or downstream verification."
    )
    return category, bounded_priority, explanation


def generate_relationship_candidates(
    db: Session,
    case_id: int,
    config: Optional[CandidateGenerationConfig] = None,
) -> Dict[str, Any]:
    """Deterministically screen and persist case-isolated RelationshipCandidate rows for a case."""
    _validate_case_or_lookup(db, case_id)
    cfg = config or CandidateGenerationConfig()
    run_ts = datetime.now(timezone.utc)
    run_limitations: List[str] = []
    telemetry: Dict[str, Any] = {
        "incompatible_text_embeddings_skipped": 0,
        "incompatible_visual_embeddings_skipped": 0,
        "suppressed_unknown_temporal_claims": 0,
        "truncated_pairs_count": 0,
    }

    all_case_claims = (
        db.query(EvidenceClaim)
        .filter(EvidenceClaim.case_id == case_id)
        .order_by(EvidenceClaim.id.asc())
        .all()
    )
    superseded_claim_ids = {c.id for c in all_case_claims if c.is_superseded}
    active_claims = (
        all_case_claims
        if cfg.include_superseded
        else [c for c in all_case_claims if not c.is_superseded]
    )

    ev_rows = db.query(Evidence).filter(Evidence.case_id == case_id).all()
    ev_by_id = {ev.id: ev for ev in ev_rows}
    claims_by_ev: Dict[int, List[EvidenceClaim]] = {}
    for c in active_claims:
        if c.case_id != case_id or c.evidence_id not in ev_by_id:
            raise RuntimeError(
                f"Case isolation violation: Claim {c.id} (case={c.case_id}, ev={c.evidence_id}) outside case {case_id}."
            )
        claims_by_ev.setdefault(c.evidence_id, []).append(c)

    # Mark previously stored candidates whose endpoint claims became superseded
    existing_rows = (
        db.query(RelationshipCandidate)
        .filter(RelationshipCandidate.case_id == case_id)
        .all()
    )
    existing_by_pair: Dict[Tuple[int, int], RelationshipCandidate] = {
        (r.canonical_claim_a_id, r.canonical_claim_b_id): r for r in existing_rows
    }
    superseded_updated = 0
    if not cfg.include_superseded:
        for row in existing_rows:
            if (
                row.canonical_claim_a_id in superseded_claim_ids
                or row.canonical_claim_b_id in superseded_claim_ids
            ) and row.candidate_status == "PENDING_SCREENING":
                row.candidate_status = "SUPERSEDED_CLAIM_PAIR"
                gaps = list(row.limitations_and_gaps or [])
                note = "One or both endpoint claims were superseded; excluded from active screening."
                if note not in gaps:
                    gaps.append(note)
                row.limitations_and_gaps = gaps
                superseded_updated += 1

    if len(active_claims) < 2:
        if superseded_updated:
            db.commit()
        return {
            "case_id": case_id,
            "evaluated_claims_count": len(active_claims),
            "superseded_claims_skipped": 0 if cfg.include_superseded else len(superseded_claim_ids),
            "superseded_candidates_marked": superseded_updated,
            "newly_created_candidates": 0,
            "updated_existing_candidates": 0,
            "preserved_existing_candidates": len(existing_rows) - superseded_updated,
            "total_selected_candidates": 0,
            "generation_method": CANDIDATE_GENERATION_METHOD,
            "generator_version": CANDIDATE_GENERATOR_VERSION,
            "telemetry": telemetry,
            "limitations": run_limitations,
            "candidates": [],
        }

    pairs: Dict[Tuple[int, int], _PairAccumulator] = {}

    if cfg.include_same_evidence:
        _collect_same_evidence_candidates(case_id, active_claims, ev_by_id, cfg, pairs, run_limitations)
    if cfg.include_shared_entity:
        _collect_shared_entity_candidates(case_id, active_claims, ev_by_id, cfg, pairs, run_limitations)
    if cfg.include_text_similarity or cfg.include_visual_similarity:
        _collect_embedding_candidates(db, case_id, claims_by_ev, cfg, pairs, run_limitations, telemetry)
    if cfg.include_temporal_proximity:
        _collect_temporal_proximity_candidates(db, case_id, active_claims, ev_by_id, cfg, pairs, run_limitations, telemetry)

    scored_rows: List[Tuple[str, float, str, _PairAccumulator]] = []
    for acc in pairs.values():
        if not acc.signals:
            continue
        category, priority, explanation = _classify_and_score_pair(acc, cfg)
        scored_rows.append((category, priority, explanation, acc))

    # Deterministic ordering: highest priority first, then canonical claim IDs ascending
    scored_rows.sort(
        key=lambda item: (-item[1], item[3].claim_a.id, item[3].claim_b.id)
    )

    if len(scored_rows) > cfg.max_candidates:
        telemetry["truncated_pairs_count"] = len(scored_rows) - cfg.max_candidates
        run_limitations.append(
            f"Candidate set truncated deterministically from {len(scored_rows)} to max_candidates={cfg.max_candidates}."
        )
        scored_rows = scored_rows[: cfg.max_candidates]

    newly_created = 0
    updated_existing = 0
    preserved_existing = 0
    selected_models: List[RelationshipCandidate] = []

    try:
        for category, priority, explanation, acc in scored_rows:
            pair_key = (acc.claim_a.id, acc.claim_b.id)
            signals_sorted = sorted(acc.signals)
            combined_limitations = list(dict.fromkeys(acc.limitations + run_limitations))

            existing = existing_by_pair.get(pair_key)
            if existing is not None:
                if existing.candidate_status in ("DISMISSED", "PROMOTED_TO_RELATIONSHIP"):
                    preserved_existing += 1
                    selected_models.append(existing)
                    continue
                if existing.candidate_status == "PENDING_SCREENING" and (
                    existing.candidate_category == category
                    and existing.retrieval_signals == signals_sorted
                    and existing.similarity_scores == acc.similarity_scores
                    and existing.temporal_compatibility == acc.temporal_compatibility
                    and math.isclose(existing.priority_score, priority, rel_tol=0.0, abs_tol=1e-6)
                    and existing.generator_version == CANDIDATE_GENERATOR_VERSION
                ):
                    preserved_existing += 1
                    selected_models.append(existing)
                    continue

                existing.source_claim_id = acc.claim_a.id
                existing.target_claim_id = acc.claim_b.id
                existing.candidate_category = category
                existing.candidate_status = "PENDING_SCREENING"
                existing.retrieval_signals = signals_sorted
                existing.similarity_scores = acc.similarity_scores
                existing.temporal_compatibility = acc.temporal_compatibility
                existing.priority_score = priority
                existing.generation_method = CANDIDATE_GENERATION_METHOD
                existing.generator_version = CANDIDATE_GENERATOR_VERSION
                existing.generated_at = run_ts
                existing.selection_explanation = explanation
                existing.limitations_and_gaps = combined_limitations
                updated_existing += 1
                selected_models.append(existing)
            else:
                new_cand = RelationshipCandidate(
                    case_id=case_id,
                    source_claim_id=acc.claim_a.id,
                    target_claim_id=acc.claim_b.id,
                    canonical_claim_a_id=acc.claim_a.id,
                    canonical_claim_b_id=acc.claim_b.id,
                    evidence_a_id=acc.claim_a.evidence_id,
                    evidence_b_id=acc.claim_b.evidence_id,
                    candidate_category=category,
                    candidate_status="PENDING_SCREENING",
                    retrieval_signals=signals_sorted,
                    similarity_scores=acc.similarity_scores,
                    temporal_compatibility=acc.temporal_compatibility,
                    priority_score=priority,
                    generation_method=CANDIDATE_GENERATION_METHOD,
                    generator_version=CANDIDATE_GENERATOR_VERSION,
                    generated_at=run_ts,
                    selection_explanation=explanation,
                    limitations_and_gaps=combined_limitations,
                )
                db.add(new_cand)
                existing_by_pair[pair_key] = new_cand
                newly_created += 1
                selected_models.append(new_cand)

        db.commit()
        for m in selected_models:
            db.refresh(m)
    except Exception:
        db.rollback()
        raise

    return {
        "case_id": case_id,
        "evaluated_claims_count": len(active_claims),
        "superseded_claims_skipped": 0 if cfg.include_superseded else len(superseded_claim_ids),
        "superseded_candidates_marked": superseded_updated,
        "newly_created_candidates": newly_created,
        "updated_existing_candidates": updated_existing,
        "preserved_existing_candidates": preserved_existing,
        "total_selected_candidates": len(selected_models),
        "generation_method": CANDIDATE_GENERATION_METHOD,
        "generator_version": CANDIDATE_GENERATOR_VERSION,
        "telemetry": telemetry,
        "limitations": run_limitations,
        "candidates": selected_models,
    }


def list_relationship_candidates(
    db: Session,
    case_id: int,
    candidate_category: Optional[str] = None,
    candidate_status: Optional[str] = None,
    claim_id: Optional[int] = None,
    evidence_id: Optional[int] = None,
    include_superseded_pairs: bool = False,
    skip: int = 0,
    limit: int = 50,
) -> Dict[str, Any]:
    """List persisted RelationshipCandidate rows strictly scoped to case_id with deterministic ordering."""
    _validate_case_or_lookup(db, case_id)

    if candidate_category is not None and candidate_category not in CANDIDATE_CATEGORIES:
        raise ValueError(
            f"Invalid candidate_category '{candidate_category}'. Allowed: {CANDIDATE_CATEGORIES}"
        )
    if candidate_status is not None and candidate_status not in CANDIDATE_STATUSES:
        raise ValueError(
            f"Invalid candidate_status '{candidate_status}'. Allowed: {CANDIDATE_STATUSES}"
        )

    if evidence_id is not None:
        ev = (
            db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.case_id == case_id)
            .first()
        )
        if not ev:
            raise LookupError(f"Evidence ID {evidence_id} not found in Case ID {case_id}.")

    if claim_id is not None:
        cl = (
            db.query(EvidenceClaim)
            .filter(EvidenceClaim.id == claim_id, EvidenceClaim.case_id == case_id)
            .first()
        )
        if not cl:
            raise LookupError(f"Claim ID {claim_id} not found in Case ID {case_id}.")

    q = db.query(RelationshipCandidate).filter(RelationshipCandidate.case_id == case_id)

    if not include_superseded_pairs and candidate_status != "SUPERSEDED_CLAIM_PAIR":
        q = q.filter(RelationshipCandidate.candidate_status != "SUPERSEDED_CLAIM_PAIR")
    if candidate_category:
        q = q.filter(RelationshipCandidate.candidate_category == candidate_category)
    if candidate_status:
        q = q.filter(RelationshipCandidate.candidate_status == candidate_status)
    if evidence_id is not None:
        q = q.filter(
            (RelationshipCandidate.evidence_a_id == evidence_id)
            | (RelationshipCandidate.evidence_b_id == evidence_id)
        )
    if claim_id is not None:
        q = q.filter(
            (RelationshipCandidate.canonical_claim_a_id == claim_id)
            | (RelationshipCandidate.canonical_claim_b_id == claim_id)
        )

    total = q.count()
    items = (
        q.order_by(
            RelationshipCandidate.priority_score.desc(),
            RelationshipCandidate.canonical_claim_a_id.asc(),
            RelationshipCandidate.canonical_claim_b_id.asc(),
            RelationshipCandidate.id.asc(),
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
