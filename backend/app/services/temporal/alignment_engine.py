"""Unified case-level temporal alignment engine combining timezone normalization, clock offset, and drift models."""

from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from app.models.case import Case
from app.models.evidence import Evidence
from app.models.processing_log import ProcessingLog
from app.models.temporal import ClockOffsetEstimate, TemporalObservation
from app.services.temporal.clock_analyzer import (
    AnchorPoint,
    ClockModelResult,
    GPS_SHUTTER_SYNC_ALLOWANCE_SECONDS,
    estimate_clock_model,
)
from app.services.temporal.timezone_normalizer import (
    PRECISION_UNCERTAINTY_SECONDS,
    as_utc,
    parse_and_normalize_timestamp,
)

logger = logging.getLogger(__name__)


def _snapshot_observation_state(obs: TemporalObservation) -> Optional[Dict[str, Any]]:
    """Create immutable audit snapshot of an existing alignment state before updating."""
    if obs.alignment_status == "UNPROCESSED":
        return None
    aligned_dt = as_utc(obs.aligned_timestamp_utc)
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "alignment_status": obs.alignment_status,
        "aligned_timestamp_utc": aligned_dt.isoformat() if aligned_dt else None,
        "clock_estimate_id": obs.clock_estimate_id,
        "clock_offset_seconds": obs.clock_offset_seconds,
        "clock_drift_rate": obs.clock_drift_rate,
        "uncertainty_seconds": obs.uncertainty_seconds,
        "extraction_method": obs.extraction_method,
        "explanation": (obs.reliability_metadata or {}).get("explanation"),
    }


def _build_gps_auto_anchors(
    observations: List[TemporalObservation],
) -> Dict[str, Tuple[str, List[AnchorPoint], bool]]:
    """Detect exact same-shutter GPS UTC vs EXIF device clock pairs per image evidence item."""
    by_evidence: Dict[int, List[TemporalObservation]] = {}
    for obs in observations:
        by_evidence.setdefault(obs.evidence_id, []).append(obs)

    grouped: Dict[str, List[AnchorPoint]] = {}
    for ev_obs in by_evidence.values():
        gps_obs = next(
            (o for o in ev_obs if o.source_field == "EXIF:GPSTimeStamp" and o.timestamp_utc is not None),
            None,
        )
        cam_obs = next(
            (
                o
                for o in ev_obs
                if o.source_field in ("EXIF:DateTimeOriginal", "EXIF:DateTime")
                and o.timestamp_utc is not None
            ),
            None,
        )
        if gps_obs and cam_obs and cam_obs.source_identifier:
            dev_id = cam_obs.source_identifier
            grouped.setdefault(dev_id, []).append(
                AnchorPoint(
                    reference_time_utc=as_utc(gps_obs.timestamp_utc),  # type: ignore[arg-type]
                    device_time_utc=as_utc(cam_obs.timestamp_utc),  # type: ignore[arg-type]
                    observation_id=cam_obs.id,
                    label=f"EXIF GPS vs {cam_obs.source_field} (evidence #{cam_obs.evidence_id})",
                    base_uncertainty_seconds=max(
                        float(cam_obs.uncertainty_seconds or 0.5),
                        float(gps_obs.uncertainty_seconds or 0.5),
                    ),
                    sync_uncertainty_seconds=GPS_SHUTTER_SYNC_ALLOWANCE_SECONDS,
                )
            )

    return {
        dev_id: ("EXIF_GPS_UTC (uncorroborated single-frame fix assumption)", pts, True)
        for dev_id, pts in grouped.items()
    }


def align_case_temporal_observations(
    db: Session,
    case_id: int,
    anchor_specifications: Optional[List[Dict[str, Any]]] = None,
    target_devices: Optional[List[str]] = None,
    auto_detect_gps_anchors: bool = True,
) -> Dict[str, Any]:
    """Align case temporal observations into a provenance-tracked chronological UTC timeline.

    Preserves all historical alignment runs in `alignment_history` and keeps superseded
    `ClockOffsetEstimate` records (`is_active=False`) instead of deleting/overwriting history.
    """
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise LookupError(f"Investigation Case ID {case_id} not found.")

    observations = (
        db.query(TemporalObservation)
        .filter(TemporalObservation.case_id == case_id)
        .order_by(TemporalObservation.id.asc())
        .all()
    )

    obs_by_id = {o.id: o for o in observations}

    # Build device -> (reference_source, AnchorPoints, prefer_measured_single)
    device_anchor_inputs: Dict[str, Tuple[str, List[AnchorPoint], bool]] = {}

    if auto_detect_gps_anchors:
        device_anchor_inputs.update(_build_gps_auto_anchors(observations))

    # Explicit anchor specifications supplied by caller override/augment auto-detected pairs
    if anchor_specifications:
        for spec in anchor_specifications:
            dev_id = str(spec["device_identifier"]).strip()
            ref_src = str(spec.get("reference_source") or "ANALYST_REFERENCE_ANCHOR").strip()
            pts: List[AnchorPoint] = []
            for raw_a in spec.get("anchors", []):
                obs_id = raw_a.get("observation_id")
                dev_time_utc: Optional[datetime] = None
                base_unc = 0.5
                if obs_id is not None:
                    obs = obs_by_id.get(obs_id)
                    if not obs:
                        raise LookupError(
                            f"Anchor observation ID {obs_id} not found in Case ID {case_id}."
                        )
                    if obs.timestamp_utc is None:
                        raise ValueError(
                            f"Anchor observation ID {obs_id} lacks a normalized UTC timestamp "
                            f"(timezone_status={obs.timezone_status})."
                        )
                    dev_time_utc = as_utc(obs.timestamp_utc)
                    base_unc = float(obs.uncertainty_seconds or 0.5)
                elif raw_a.get("device_time_raw"):
                    p_dev = parse_and_normalize_timestamp(raw_a["device_time_raw"])
                    if p_dev.timestamp_utc is None:
                        raise ValueError(
                            f"Device anchor timestamp '{raw_a['device_time_raw']}' could not be "
                            f"normalized to UTC ({p_dev.timezone_status})."
                        )
                    dev_time_utc = p_dev.timestamp_utc
                    base_unc = float(p_dev.base_uncertainty_seconds or 0.5)
                else:
                    raise ValueError("Each anchor requires either 'observation_id' or 'device_time_raw'.")

                p_ref = parse_and_normalize_timestamp(raw_a["reference_time_raw"])
                if p_ref.timestamp_utc is None:
                    raise ValueError(
                        f"Reference anchor timestamp '{raw_a['reference_time_raw']}' must resolve "
                        f"to an authoritative UTC timestamp ({p_ref.timezone_status})."
                    )

                assert dev_time_utc is not None
                pts.append(
                    AnchorPoint(
                        reference_time_utc=p_ref.timestamp_utc,
                        device_time_utc=dev_time_utc,
                        observation_id=obs_id,
                        label=raw_a.get("label"),
                        base_uncertainty_seconds=max(
                            base_unc, float(p_ref.base_uncertainty_seconds or 0.5)
                        ),
                    )
                )
            device_anchor_inputs[dev_id] = (ref_src, pts, False)

    # Fit clock offset/drift models and store them separately in clock_offset_estimates
    active_models: Dict[str, Tuple[ClockOffsetEstimate, ClockModelResult]] = {}

    try:
        for dev_id, (ref_src, pts, prefer_measured) in device_anchor_inputs.items():
            model_res = estimate_clock_model(
                device_identifier=dev_id,
                reference_source=ref_src,
                anchors=pts,
                prefer_measured_single=prefer_measured,
            )

            # Deactivate prior estimates for this device without deleting historical records
            (
                db.query(ClockOffsetEstimate)
                .filter(
                    ClockOffsetEstimate.case_id == case_id,
                    ClockOffsetEstimate.device_identifier == dev_id,
                    ClockOffsetEstimate.is_active.is_(True),
                )
                .update({"is_active": False}, synchronize_session="fetch")
            )

            est_notes = model_res.notes
            if "EXIF_GPS_UTC" in ref_src:
                est_notes += (
                    f" GPS assumption: Assumes EXIF GPSTimeStamp reflects current satellite fix "
                    f"at shutter exposure (±{GPS_SHUTTER_SYNC_ALLOWANCE_SECONDS:.1f}s sync allowance)."
                )

            est_row = ClockOffsetEstimate(
                case_id=case_id,
                device_identifier=model_res.device_identifier,
                reference_source=model_res.reference_source,
                model_type=model_res.model_type,
                measurement_kind=model_res.measurement_kind,
                estimation_method=model_res.estimation_method,
                offset_seconds=model_res.offset_seconds,
                drift_rate_sps=model_res.drift_rate_sps,
                reference_epoch_utc=model_res.reference_epoch_utc,
                anchor_count=model_res.anchor_count,
                supporting_anchors=model_res.supporting_anchors,
                residual_error_seconds=model_res.residual_error_seconds,
                uncertainty_seconds=model_res.uncertainty_seconds,
                is_active=True,
                notes=est_notes.strip(),
            )
            db.add(est_row)
            db.flush()
            active_models[dev_id] = (est_row, model_res)

        # Load any previously stored ACTIVE clock estimates for devices not recomputed in this run
        existing_active_rows = (
            db.query(ClockOffsetEstimate)
            .filter(
                ClockOffsetEstimate.case_id == case_id,
                ClockOffsetEstimate.is_active.is_(True),
            )
            .all()
        )
        for row in existing_active_rows:
            if row.device_identifier not in active_models:
                reconstructed = ClockModelResult(
                    device_identifier=row.device_identifier,
                    reference_source=row.reference_source,
                    model_type=row.model_type,
                    measurement_kind=row.measurement_kind,
                    estimation_method=row.estimation_method,
                    offset_seconds=row.offset_seconds,
                    drift_rate_sps=row.drift_rate_sps,
                    reference_epoch_utc=as_utc(row.reference_epoch_utc),
                    anchor_count=row.anchor_count,
                    inlier_count=sum(1 for a in (row.supporting_anchors or []) if not a.get("is_outlier")),
                    supporting_anchors=row.supporting_anchors or [],
                    residual_error_seconds=row.residual_error_seconds,
                    uncertainty_seconds=row.uncertainty_seconds,
                    notes=row.notes or "",
                )
                active_models[row.device_identifier] = (row, reconstructed)

        target_device_set = set(target_devices or [])
        status_counts: Dict[str, int] = {}
        touched_evidence_ids = set()

        for obs in observations:
            touched_evidence_ids.add(obs.evidence_id)
            prior_snapshot = _snapshot_observation_state(obs)
            if prior_snapshot is not None:
                hist = list(obs.alignment_history or [])
                hist.append(prior_snapshot)
                obs.alignment_history = hist

            meta = dict(obs.reliability_metadata or {})
            quant_hw = float(
                PRECISION_UNCERTAINTY_SECONDS.get(obs.timestamp_precision, 0.5)
            )

            # 1. Invalid / nonexistent timestamps remain unaligned
            if obs.timezone_status in ("INVALID", "NONEXISTENT_LOCAL") or obs.alignment_status == "INVALID_TIMESTAMP":
                obs.alignment_status = "INVALID_TIMESTAMP"
                obs.aligned_timestamp_utc = None
                meta["explanation"] = "Invalid or nonexistent calendar/DST timestamp cannot be aligned."

            # 2. Ambiguous DST or low-precision partial dates remain unaligned (precision barrier, independent of TZ)
            elif obs.timezone_status == "AMBIGUOUS_LOCAL" or obs.timestamp_precision in (
                "DATE_ONLY", "MONTH_ONLY", "YEAR_ONLY", "TIME_ONLY"
            ):
                obs.alignment_status = "REVIEW_REQUIRED"
                obs.aligned_timestamp_utc = None
                obs.uncertainty_seconds = quant_hw
                meta["uncertainty_definition"] = "max_calendar_or_precision_half_bound"
                meta["explanation"] = (
                    f"Low-precision ({obs.timestamp_precision}) or ambiguous DST timestamp preserved "
                    f"(timezone_status={obs.timezone_status}) without inventing UTC instant."
                )

            # 3. Unknown timezone timestamps (with sub-day time) are NEVER silently assigned UTC/local
            elif obs.timestamp_utc is None or obs.timezone_status == "UNKNOWN":
                obs.alignment_status = "TIMEZONE_UNKNOWN"
                obs.aligned_timestamp_utc = None
                obs.uncertainty_seconds = quant_hw
                meta["uncertainty_definition"] = "quantization_half_width"
                meta["explanation"] = (
                    "Missing timezone or year metadata; UTC alignment withheld to preserve forensic fidelity."
                )

            # 4. EXIF GPS UTC observations stay NORMALIZED (not shifted by camera offset)
            elif obs.source_field == "EXIF:GPSTimeStamp":
                obs.alignment_status = "NORMALIZED"
                obs.aligned_timestamp_utc = as_utc(obs.timestamp_utc)
                obs.clock_estimate_id = None
                obs.clock_offset_seconds = 0.0
                obs.clock_drift_rate = None
                obs.uncertainty_seconds = quant_hw
                obs.extraction_method = "normalized"
                meta["uncertainty_definition"] = "quantization_half_width"
                meta["explanation"] = (
                    "EXIF GPS UTC timestamp normalized directly; assumes receiver satellite fix reflects capture time."
                )

            else:
                # Look up active clock model strictly within the same case
                matched_pair = None
                for candidate_key in (obs.source_identifier, f"evidence:{obs.evidence_id}"):
                    if candidate_key and candidate_key in active_models:
                        matched_pair = active_models[candidate_key]
                        break

                if matched_pair is not None:
                    est_row, model_res = matched_pair
                    if est_row.case_id != obs.case_id or not est_row.is_active:
                        raise RuntimeError(
                            f"Clock model applicability violation: estimate={est_row.id} "
                            f"(case={est_row.case_id}, active={est_row.is_active}) vs obs.case_id={obs.case_id}."
                        )

                    corrected_utc, unc_1sigma, new_status, explanation = model_res.correct_timestamp(
                        obs.timestamp_utc, obs_base_uncertainty=quant_hw
                    )
                    budget = model_res.compute_uncertainty_budget(obs.timestamp_utc, obs_quant_half_width=quant_hw)
                    obs.clock_estimate_id = est_row.id
                    obs.clock_offset_seconds = model_res.offset_seconds
                    obs.clock_drift_rate = model_res.drift_rate_sps
                    obs.uncertainty_seconds = unc_1sigma
                    obs.aligned_timestamp_utc = corrected_utc
                    obs.alignment_status = new_status
                    if new_status in ("ALIGNED", "PARTIALLY_ALIGNED"):
                        obs.extraction_method = (
                            "clock_drift_corrected"
                            if model_res.model_type == "OFFSET_AND_DRIFT"
                            else "clock_offset_corrected"
                        )
                    meta["explanation"] = explanation
                    meta["clock_model_type"] = model_res.model_type
                    meta["clock_measurement_kind"] = model_res.measurement_kind
                    meta["uncertainty_definition"] = budget["uncertainty_definition"]
                    meta["uncertainty_budget"] = budget
                elif obs.source_identifier in target_device_set or f"evidence:{obs.evidence_id}" in target_device_set:
                    obs.alignment_status = "INSUFFICIENT_ANCHORS"
                    obs.aligned_timestamp_utc = None
                    obs.uncertainty_seconds = quant_hw
                    meta["uncertainty_definition"] = "quantization_half_width"
                    meta["explanation"] = (
                        f"Device '{obs.source_identifier}' flagged as requiring clock calibration, "
                        "but insufficient anchor observations exist."
                    )
                else:
                    obs.alignment_status = "NORMALIZED"
                    obs.aligned_timestamp_utc = as_utc(obs.timestamp_utc)
                    obs.uncertainty_seconds = quant_hw
                    obs.extraction_method = "normalized"
                    meta["uncertainty_definition"] = "quantization_half_width"
                    meta["explanation"] = "Normalized to UTC; no clock offset model applied."

            obs.reliability_metadata = meta
            status_counts[obs.alignment_status] = status_counts.get(obs.alignment_status, 0) + 1

        # Audit alignment execution in ProcessingLog for affected evidence items
        for ev_id in sorted(touched_evidence_ids):
            db.add(
                ProcessingLog(
                    evidence_id=ev_id,
                    processing_stage="temporal_alignment",
                    status="success",
                    message=(
                        f"Case {case_id} temporal alignment completed "
                        f"({len(active_models)} active clock model(s))."
                    ),
                )
            )

        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "case_id": case_id,
        "total_observations_evaluated": len(observations),
        "active_clock_models": len(active_models),
        "status_breakdown": status_counts,
        "clock_estimate_ids": [pair[0].id for pair in active_models.values()],
    }
