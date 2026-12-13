"""Clock offset and linear drift estimation with robust outlier detection and uncertainty propagation.

Linear clock model:
    device_time = reference_time + offset + drift_rate * (reference_time - t0)

Sign convention:
    offset_seconds = (device_time - reference_time).total_seconds()
    Positive offset -> device clock runs FAST relative to reference UTC.
    Negative offset -> device clock runs SLOW relative to reference UTC.
    Drift rate unit -> seconds per second (s/s, dimensionless). Derived s/day is also reported.

Inverting to recover corrected reference time:
    corrected_utc = t0 + (device_time - t0 - offset_seconds) / (1.0 + drift_rate)
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from app.services.temporal.timezone_normalizer import (
    as_utc,
    quantization_half_width_to_sigma,
)


MAX_PLAUSIBLE_DRIFT_RATE_SPS = 0.02  # > 2% clock skew (>1728 s/day) indicates reset/tampering/inconsistency
INLIER_RMSE_LIMIT_SECONDS = 15.0
OFFSET_PROXIMITY_WINDOW_SECONDS = 86400.0  # 24h applicability window for uncalibrated constant offset models
GPS_SHUTTER_SYNC_ALLOWANCE_SECONDS = 2.0  # Conservative GPS-fix vs shutter non-simultaneity allowance


@dataclass
class AnchorPoint:
    """Pair of synchronized device and reference UTC timestamps for clock modeling."""

    reference_time_utc: datetime
    device_time_utc: datetime
    observation_id: Optional[int] = None
    label: Optional[str] = None
    base_uncertainty_seconds: float = 0.5  # Uniform quantization half-width bound (a)
    sync_uncertainty_seconds: float = 0.0  # Non-simultaneity / receiver synchronization 1-sigma allowance


@dataclass
class ClockModelResult:
    """Output of offset/drift estimation including diagnostics, residuals, and inlier/outlier audit."""

    device_identifier: str
    reference_source: str
    model_type: str  # OFFSET_ONLY, OFFSET_AND_DRIFT, INSUFFICIENT, INCONSISTENT
    measurement_kind: str  # MEASURED, ESTIMATED
    estimation_method: str
    offset_seconds: Optional[float]
    drift_rate_sps: Optional[float]
    reference_epoch_utc: Optional[datetime]
    anchor_count: int
    inlier_count: int
    supporting_anchors: List[Dict[str, Any]] = field(default_factory=list)
    residual_error_seconds: Optional[float] = None
    uncertainty_seconds: Optional[float] = None
    offset_se_seconds: Optional[float] = None
    drift_se_sps: Optional[float] = None
    anchor_span_seconds: float = 0.0
    notes: str = ""

    def compute_uncertainty_budget(
        self,
        device_time_utc: datetime,
        obs_quant_half_width: float = 0.5,
    ) -> Dict[str, Any]:
        """Compute statistically homogeneous GUM 1-sigma combined uncertainty & 95% expanded interval."""
        dev_utc = as_utc(device_time_utc)
        obs_sigma = quantization_half_width_to_sigma(obs_quant_half_width)

        if self.model_type == "OFFSET_ONLY":
            model_sigma = float(self.uncertainty_seconds or quantization_half_width_to_sigma(1.0))
            u_c = math.sqrt(obs_sigma ** 2 + model_sigma ** 2)
            expanded_95 = 2.0 * u_c
            return {
                "uncertainty_definition": "combined_standard_uncertainty_1sigma",
                "obs_quantization_half_width_s": round(obs_quant_half_width, 6),
                "obs_standard_uncertainty_1sigma_s": round(obs_sigma, 6),
                "model_standard_uncertainty_1sigma_s": round(model_sigma, 6),
                "combined_standard_uncertainty_1sigma_s": round(u_c, 6),
                "expanded_uncertainty_95_s": round(expanded_95, 6),
            }

        t0 = as_utc(self.reference_epoch_utc) or dev_utc
        r = float(self.drift_rate_sps or 0.0)
        denom = 1.0 + r
        elapsed_dev = (dev_utc - t0).total_seconds() if (dev_utc and t0) else 0.0
        elapsed_ref = (elapsed_dev - float(self.offset_seconds or 0.0)) / denom if abs(denom) > 1e-6 else 0.0

        se_offset = float(self.offset_se_seconds or 0.288675)
        se_drift = float(self.drift_se_sps or 0.0)
        res_err = float(self.residual_error_seconds or 0.0)
        model_sigma = math.sqrt(se_offset ** 2 + (se_drift * elapsed_ref) ** 2 + res_err ** 2)
        u_c = math.sqrt(obs_sigma ** 2 + model_sigma ** 2)
        expanded_95 = 2.0 * u_c
        return {
            "uncertainty_definition": "combined_standard_uncertainty_1sigma",
            "obs_quantization_half_width_s": round(obs_quant_half_width, 6),
            "obs_standard_uncertainty_1sigma_s": round(obs_sigma, 6),
            "model_standard_uncertainty_1sigma_s": round(model_sigma, 6),
            "combined_standard_uncertainty_1sigma_s": round(u_c, 6),
            "expanded_uncertainty_95_s": round(expanded_95, 6),
            "rmse_1sigma_s": round(res_err, 6),
            "offset_se_1sigma_s": round(se_offset, 6),
            "drift_extrapolation_se_1sigma_s": round(abs(se_drift * elapsed_ref), 6),
        }

    def correct_timestamp(
        self,
        device_time_utc: datetime,
        obs_base_uncertainty: float = 0.5,
    ) -> Tuple[Optional[datetime], Optional[float], str, str]:
        """Apply this clock model to a normalized UTC device timestamp.

        Returns:
            (corrected_utc, combined_standard_uncertainty_1sigma_seconds, alignment_status, explanation)
        """
        dev_utc = as_utc(device_time_utc)
        if dev_utc is None:
            return None, None, "TIMEZONE_UNKNOWN", "Cannot correct observation lacking normalized UTC timestamp."

        if self.model_type == "INCONSISTENT":
            return (
                None,
                self.uncertainty_seconds or quantization_half_width_to_sigma(obs_base_uncertainty),
                "REVIEW_REQUIRED",
                f"Clock anchors are inconsistent ({self.notes}); automatic correction withheld.",
            )

        if self.model_type == "INSUFFICIENT" or self.offset_seconds is None:
            return (
                None,
                obs_base_uncertainty,
                "INSUFFICIENT_ANCHORS",
                self.notes or "Insufficient clock anchors.",
            )

        budget = self.compute_uncertainty_budget(dev_utc, obs_quant_half_width=obs_base_uncertainty)
        u_c = budget["combined_standard_uncertainty_1sigma_s"]

        if self.model_type == "OFFSET_ONLY":
            corrected = dev_utc - timedelta(seconds=self.offset_seconds)
            t0 = as_utc(self.reference_epoch_utc) or corrected
            dist_from_anchor = abs((corrected - t0).total_seconds())
            outside_24h = dist_from_anchor > OFFSET_PROXIMITY_WINDOW_SECONDS

            # Single uncorroborated observation or GPS-pair observed delta or extrapolated >24h -> PARTIALLY_ALIGNED
            if self.anchor_count == 1 or outside_24h:
                status = "PARTIALLY_ALIGNED"
            else:
                status = "ALIGNED"

            explanation = (
                f"Applied constant clock offset {self.offset_seconds:+.3f}s "
                f"(method={self.estimation_method}, kind={self.measurement_kind}, anchors={self.anchor_count}, "
                f"1-sigma=±{u_c:.3f}s, 95%-expanded=±{budget['expanded_uncertainty_95_s']:.3f}s)."
            )
            if self.measurement_kind == "OBSERVED_DELTA":
                explanation += (
                    " Direct single-pair observed delta (not independently corroborated calibration; "
                    "assumes reference fix was concurrent with shutter)."
                )
            if outside_24h:
                explanation += (
                    f" Applied {dist_from_anchor / 3600.0:.1f}h from anchor epoch (>24h window; marked PARTIALLY_ALIGNED)."
                )
            return corrected, u_c, status, explanation

        # OFFSET_AND_DRIFT
        t0 = as_utc(self.reference_epoch_utc) or dev_utc
        r = float(self.drift_rate_sps or 0.0)
        denom = 1.0 + r
        if abs(denom) < 1e-6:
            return None, None, "REVIEW_REQUIRED", "Degenerate clock drift slope; review required."

        elapsed_dev = (dev_utc - t0).total_seconds()
        elapsed_ref = (elapsed_dev - self.offset_seconds) / denom
        corrected = t0 + timedelta(seconds=elapsed_ref)

        # Flag PARTIALLY_ALIGNED if extrapolating beyond [t0 - span, t0 + 2*span] or u_c > 30s
        outside_span = (
            self.anchor_span_seconds > 0
            and (elapsed_ref < -self.anchor_span_seconds or elapsed_ref > 2.0 * self.anchor_span_seconds)
        )
        status = "PARTIALLY_ALIGNED" if (outside_span or u_c > 30.0) else "ALIGNED"
        drift_per_day = r * 86400.0
        res_err = float(self.residual_error_seconds or 0.0)
        explanation = (
            f"Applied linear offset+drift correction: offset={self.offset_seconds:+.3f}s, "
            f"drift={r:+.6e} s/s ({drift_per_day:+.2f} s/day) relative to t0={t0.isoformat()}, "
            f"inliers={self.inlier_count}/{self.anchor_count}, RMSE={res_err:.3f}s, "
            f"1-sigma=±{u_c:.3f}s (95%-expanded=±{budget['expanded_uncertainty_95_s']:.3f}s)."
        )
        if outside_span:
            explanation += " Extrapolated beyond anchor observation span (marked PARTIALLY_ALIGNED)."
        return corrected, u_c, status, explanation


def estimate_clock_model(
    device_identifier: str,
    reference_source: str,
    anchors: List[AnchorPoint],
    prefer_measured_single: bool = False,
) -> ClockModelResult:
    """Estimate constant offset or linear offset+drift model from anchor pairs."""
    if not anchors:
        return ClockModelResult(
            device_identifier=device_identifier,
            reference_source=reference_source,
            model_type="INSUFFICIENT",
            measurement_kind="ESTIMATED",
            estimation_method="rejected_no_anchors",
            offset_seconds=None,
            drift_rate_sps=None,
            reference_epoch_utc=None,
            anchor_count=0,
            inlier_count=0,
            notes="No synchronized reference anchor pairs provided.",
        )

    # Sort anchors chronologically by reference UTC timestamp
    sorted_anchors = sorted(anchors, key=lambda a: as_utc(a.reference_time_utc))  # type: ignore[arg-type]
    t0 = as_utc(sorted_anchors[0].reference_time_utc)
    assert t0 is not None

    x = np.array([(as_utc(a.reference_time_utc) - t0).total_seconds() for a in sorted_anchors], dtype=np.float64)  # type: ignore[operator]
    y = np.array([(as_utc(a.device_time_utc) - as_utc(a.reference_time_utc)).total_seconds() for a in sorted_anchors], dtype=np.float64)  # type: ignore[operator]
    n = len(sorted_anchors)
    span = float(np.max(x) - np.min(x)) if n > 1 else 0.0

    # Single anchor: Offset-only (cannot claim drift or validated calibration from 1 anchor)
    if n == 1:
        a = sorted_anchors[0]
        offset_val = round(float(y[0]), 6)
        anchor_sigma = quantization_half_width_to_sigma(float(a.base_uncertainty_seconds))
        sync_sigma = float(a.sync_uncertainty_seconds or 0.0)
        unc_1sigma = round(math.sqrt(anchor_sigma ** 2 + sync_sigma ** 2), 6)
        return ClockModelResult(
            device_identifier=device_identifier,
            reference_source=reference_source,
            model_type="OFFSET_ONLY",
            measurement_kind="OBSERVED_DELTA" if prefer_measured_single else "ESTIMATED",
            estimation_method="direct_reference_delta",
            offset_seconds=offset_val,
            drift_rate_sps=None,
            reference_epoch_utc=t0,
            anchor_count=1,
            inlier_count=1,
            supporting_anchors=[
                {
                    "observation_id": a.observation_id,
                    "label": a.label,
                    "reference_time_utc": as_utc(a.reference_time_utc).isoformat(),  # type: ignore[union-attr]
                    "device_time_utc": as_utc(a.device_time_utc).isoformat(),  # type: ignore[union-attr]
                    "delta_seconds": offset_val,
                    "residual_seconds": 0.0,
                    "is_outlier": False,
                }
            ],
            residual_error_seconds=0.0,
            uncertainty_seconds=unc_1sigma,
            offset_se_seconds=unc_1sigma,
            drift_se_sps=None,
            anchor_span_seconds=0.0,
            notes=(
                "Single-pair observed timestamp delta (not a validated multi-anchor clock calibration; "
                "drift estimation requires >= 3 anchors)."
            ),
        )

    # Two anchors: validate consistency; only constant offset can be reliably modeled
    if n == 2:
        diff = abs(float(y[1] - y[0]))
        max_expected_drift_diff = max(10.0, MAX_PLAUSIBLE_DRIFT_RATE_SPS * span)
        if diff > max_expected_drift_diff:
            return ClockModelResult(
                device_identifier=device_identifier,
                reference_source=reference_source,
                model_type="INCONSISTENT",
                measurement_kind="ESTIMATED",
                estimation_method="rejected_inconsistent_pair",
                offset_seconds=None,
                drift_rate_sps=None,
                reference_epoch_utc=t0,
                anchor_count=2,
                inlier_count=0,
                supporting_anchors=[
                    {
                        "observation_id": sorted_anchors[i].observation_id,
                        "label": sorted_anchors[i].label,
                        "reference_time_utc": as_utc(sorted_anchors[i].reference_time_utc).isoformat(),  # type: ignore[union-attr]
                        "device_time_utc": as_utc(sorted_anchors[i].device_time_utc).isoformat(),  # type: ignore[union-attr]
                        "delta_seconds": round(float(y[i]), 6),
                        "residual_seconds": round(diff / 2.0, 6),
                        "is_outlier": True,
                    }
                    for i in range(2)
                ],
                residual_error_seconds=round(diff / 2.0, 6),
                uncertainty_seconds=round(diff, 6),
                anchor_span_seconds=span,
                notes=(
                    f"Two anchor offsets diverge by {diff:.2f}s over {span:.1f}s "
                    f"(exceeds plausible limit {max_expected_drift_diff:.2f}s)."
                ),
            )

        mean_offset = float(np.mean(y))
        res_err = diff / 2.0
        unc = max(res_err, float(max(a.base_uncertainty_seconds for a in sorted_anchors)))
        return ClockModelResult(
            device_identifier=device_identifier,
            reference_source=reference_source,
            model_type="OFFSET_ONLY",
            measurement_kind="ESTIMATED",
            estimation_method="two_anchor_mean_offset",
            offset_seconds=round(mean_offset, 6),
            drift_rate_sps=None,
            reference_epoch_utc=t0,
            anchor_count=2,
            inlier_count=2,
            supporting_anchors=[
                {
                    "observation_id": sorted_anchors[i].observation_id,
                    "label": sorted_anchors[i].label,
                    "reference_time_utc": as_utc(sorted_anchors[i].reference_time_utc).isoformat(),  # type: ignore[union-attr]
                    "device_time_utc": as_utc(sorted_anchors[i].device_time_utc).isoformat(),  # type: ignore[union-attr]
                    "delta_seconds": round(float(y[i]), 6),
                    "residual_seconds": round(float(y[i] - mean_offset), 6),
                    "is_outlier": False,
                }
                for i in range(2)
            ],
            residual_error_seconds=round(res_err, 6),
            uncertainty_seconds=round(unc, 6),
            offset_se_seconds=round(unc, 6),
            drift_se_sps=None,
            anchor_span_seconds=span,
            notes="Offset-only estimate from 2 consistent anchors (linear drift requires >= 3 anchors).",
        )

    # N >= 3 anchors: Robust Theil-Sen regression + MAD outlier rejection
    slopes = []
    for i in range(n):
        for j in range(i + 1, n):
            dx = x[j] - x[i]
            if dx > 1.0:
                slopes.append((y[j] - y[i]) / dx)

    if slopes:
        r_ts = float(np.median(slopes))
        b_ts = float(np.median(y - r_ts * x))
    else:
        r_ts = 0.0
        b_ts = float(np.median(y))

    robust_res = y - (b_ts + r_ts * x)
    mad = float(np.median(np.abs(robust_res)))
    robust_sigma = 1.4826 * mad
    outlier_threshold = max(3.5 * robust_sigma, 5.0)
    inlier_mask = np.abs(robust_res) <= outlier_threshold
    inlier_idx = np.where(inlier_mask)[0]

    # Reject if too few inliers remain or inliers are less than majority or slope is non-physical
    if len(inlier_idx) < 2 or len(inlier_idx) < math.ceil(n / 2.0):
        return ClockModelResult(
            device_identifier=device_identifier,
            reference_source=reference_source,
            model_type="INCONSISTENT",
            measurement_kind="ESTIMATED",
            estimation_method="rejected_inconsistent_anchors",
            offset_seconds=None,
            drift_rate_sps=None,
            reference_epoch_utc=t0,
            anchor_count=n,
            inlier_count=int(len(inlier_idx)),
            supporting_anchors=[
                {
                    "observation_id": sorted_anchors[i].observation_id,
                    "label": sorted_anchors[i].label,
                    "reference_time_utc": as_utc(sorted_anchors[i].reference_time_utc).isoformat(),  # type: ignore[union-attr]
                    "device_time_utc": as_utc(sorted_anchors[i].device_time_utc).isoformat(),  # type: ignore[union-attr]
                    "delta_seconds": round(float(y[i]), 6),
                    "residual_seconds": round(float(robust_res[i]), 6),
                    "is_outlier": bool(not inlier_mask[i]),
                }
                for i in range(n)
            ],
            residual_error_seconds=round(float(np.sqrt(np.mean(robust_res ** 2))), 6),
            uncertainty_seconds=round(max(float(mad), 5.0), 6),
            anchor_span_seconds=span,
            notes=f"Too few consistent anchors ({len(inlier_idx)}/{n} inliers; MAD={mad:.2f}s).",
        )

    x_in = x[inlier_idx]
    y_in = y[inlier_idx]
    inlier_span = float(np.max(x_in) - np.min(x_in))

    # Fit OLS on inliers if span >= 60s and >= 3 inliers; check drift significance vs offset-only
    use_drift = False
    offset_est = float(np.median(y_in))
    drift_est: Optional[float] = None
    se_offset = float(np.std(y_in, ddof=1)) / math.sqrt(len(y_in)) if len(y_in) > 1 else 0.5
    se_drift: Optional[float] = None
    rmse = float(np.sqrt(np.mean((y_in - offset_est) ** 2)))

    if len(inlier_idx) >= 3 and inlier_span >= 60.0:
        x_mean = float(np.mean(x_in))
        y_mean = float(np.mean(y_in))
        sxx = float(np.sum((x_in - x_mean) ** 2))
        if sxx > 0:
            slope_ols = float(np.sum((x_in - x_mean) * (y_in - y_mean)) / sxx)
            intercept_ols = y_mean - slope_ols * x_mean
            pred_in = intercept_ols + slope_ols * x_in
            res_in = y_in - pred_in
            dof = max(1, len(y_in) - 2)
            rmse_drift = float(np.sqrt(np.sum(res_in ** 2) / dof))
            se_slope = rmse_drift / math.sqrt(sxx)
            se_int = rmse_drift * math.sqrt((1.0 / len(y_in)) + (x_mean ** 2 / sxx))

            if abs(slope_ols) > MAX_PLAUSIBLE_DRIFT_RATE_SPS:
                return ClockModelResult(
                    device_identifier=device_identifier,
                    reference_source=reference_source,
                    model_type="INCONSISTENT",
                    measurement_kind="ESTIMATED",
                    estimation_method="rejected_implausible_drift",
                    offset_seconds=None,
                    drift_rate_sps=None,
                    reference_epoch_utc=t0,
                    anchor_count=n,
                    inlier_count=int(len(inlier_idx)),
                    residual_error_seconds=round(rmse_drift, 6),
                    anchor_span_seconds=span,
                    notes=f"Estimated drift rate {slope_ols:+.6e} s/s exceeds physical clock bounds.",
                )

            cumulative_drift = abs(slope_ols * inlier_span)
            # Only adopt drift model when cumulative drift clearly exceeds residual noise
            if cumulative_drift > max(2.0 * max(rmse_drift, 0.5), 1.0):
                use_drift = True
                offset_est = intercept_ols
                drift_est = slope_ols
                rmse = rmse_drift
                se_offset = se_int
                se_drift = se_slope

    if not use_drift:
        offset_est = float(np.mean(y_in))
        res_in = y_in - offset_est
        rmse = float(np.sqrt(np.mean(res_in ** 2)))
        se_offset = max(rmse / math.sqrt(len(y_in)), 0.5)

    # Check inlier RMSE consistency threshold
    if rmse > INLIER_RMSE_LIMIT_SECONDS:
        return ClockModelResult(
            device_identifier=device_identifier,
            reference_source=reference_source,
            model_type="INCONSISTENT",
            measurement_kind="ESTIMATED",
            estimation_method="rejected_high_residual_error",
            offset_seconds=None,
            drift_rate_sps=None,
            reference_epoch_utc=t0,
            anchor_count=n,
            inlier_count=int(len(inlier_idx)),
            supporting_anchors=[
                {
                    "observation_id": sorted_anchors[i].observation_id,
                    "label": sorted_anchors[i].label,
                    "reference_time_utc": as_utc(sorted_anchors[i].reference_time_utc).isoformat(),  # type: ignore[union-attr]
                    "device_time_utc": as_utc(sorted_anchors[i].device_time_utc).isoformat(),  # type: ignore[union-attr]
                    "delta_seconds": round(float(y[i]), 6),
                    "residual_seconds": round(float(robust_res[i]), 6),
                    "is_outlier": bool(not inlier_mask[i]),
                }
                for i in range(n)
            ],
            residual_error_seconds=round(rmse, 6),
            uncertainty_seconds=round(rmse, 6),
            anchor_span_seconds=span,
            notes=f"Inlier RMSE ({rmse:.2f}s) exceeds consistency threshold ({INLIER_RMSE_LIMIT_SECONDS:.1f}s).",
        )

    final_residuals = y - (offset_est + (drift_est or 0.0) * x)
    # Convert anchor quantization half-widths to 1-sigma equivalents before combining in quadrature
    anchor_sigma_max = max(
        math.sqrt(
            quantization_half_width_to_sigma(float(sorted_anchors[i].base_uncertainty_seconds)) ** 2
            + float(sorted_anchors[i].sync_uncertainty_seconds or 0.0) ** 2
        )
        for i in inlier_idx
    )
    total_model_unc_1sigma = math.sqrt(rmse ** 2 + se_offset ** 2 + anchor_sigma_max ** 2)

    return ClockModelResult(
        device_identifier=device_identifier,
        reference_source=reference_source,
        model_type="OFFSET_AND_DRIFT" if use_drift else "OFFSET_ONLY",
        measurement_kind="ESTIMATED",
        estimation_method="theil_sen_inlier_ols_drift" if use_drift else "theil_sen_inlier_mean_offset",
        offset_seconds=round(offset_est, 6),
        drift_rate_sps=round(drift_est, 10) if drift_est is not None else None,
        reference_epoch_utc=t0,
        anchor_count=n,
        inlier_count=int(len(inlier_idx)),
        supporting_anchors=[
            {
                "observation_id": sorted_anchors[i].observation_id,
                "label": sorted_anchors[i].label,
                "reference_time_utc": as_utc(sorted_anchors[i].reference_time_utc).isoformat(),  # type: ignore[union-attr]
                "device_time_utc": as_utc(sorted_anchors[i].device_time_utc).isoformat(),  # type: ignore[union-attr]
                "delta_seconds": round(float(y[i]), 6),
                "residual_seconds": round(float(final_residuals[i]), 6),
                "is_outlier": bool(not inlier_mask[i]),
            }
            for i in range(n)
        ],
        residual_error_seconds=round(rmse, 6),
        uncertainty_seconds=round(total_model_unc_1sigma, 6),
        offset_se_seconds=round(se_offset, 6),
        drift_se_sps=round(se_drift, 12) if se_drift is not None else None,
        anchor_span_seconds=span,
        notes=(
            f"Fitted {'offset+drift' if use_drift else 'offset-only'} across {len(inlier_idx)}/{n} inliers "
            f"(RMSE={rmse:.3f}s)."
        ),
    )
