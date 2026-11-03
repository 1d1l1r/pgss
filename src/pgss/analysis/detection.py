from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt
from statistics import NormalDist

import numpy as np


@dataclass(frozen=True, slots=True)
class RoiEstimate:
    estimated_cps: float
    standard_uncertainty_cps: float
    decision_threshold_cps: float
    detection_limit_cps: float
    detected: bool
    gross_counts: float
    background_counts: float
    sideband_counts: float
    roi_start_kev: float
    roi_end_kev: float
    left_sideband_kev: tuple[float, float]
    right_sideband_kev: tuple[float, float]


def estimate_peak_roi_cps(
    counts: Sequence[float] | np.ndarray,
    energy_edges_kev: Sequence[float] | np.ndarray,
    *,
    live_time_s: float,
    energy_kev: float,
    fwhm_kev: float,
    false_positive_probability: float = 0.05,
    false_negative_probability: float = 0.05,
) -> RoiEstimate:
    """Estimate net peak CPS from a local ROI and two continuum sidebands.

    The background is interpolated as a local constant from equal-distance
    sidebands. Thresholds use a Gaussian approximation to the Poisson counting
    model. They are operational CPS thresholds, not an activity MDA.
    """

    values = np.asarray(counts, dtype=float)
    edges = np.asarray(energy_edges_kev, dtype=float)
    if values.ndim != 1 or edges.ndim != 1 or edges.size != values.size + 1:
        raise ValueError("energy edges must have exactly one more item than counts")
    if np.any(values < 0) or np.any(np.diff(edges) <= 0):
        raise ValueError("counts must be non-negative and energy edges strictly increasing")
    if live_time_s <= 0 or energy_kev <= 0 or fwhm_kev <= 0:
        raise ValueError("live time, energy and FWHM must be positive")
    if not 0 < false_positive_probability < 0.5 or not 0 < false_negative_probability < 0.5:
        raise ValueError("decision probabilities must be between 0 and 0.5")

    centers = (edges[:-1] + edges[1:]) / 2.0
    roi_bounds = (energy_kev - 1.5 * fwhm_kev, energy_kev + 1.5 * fwhm_kev)
    left_bounds = (energy_kev - 3.5 * fwhm_kev, energy_kev - 2.0 * fwhm_kev)
    right_bounds = (energy_kev + 2.0 * fwhm_kev, energy_kev + 3.5 * fwhm_kev)

    def mask(bounds: tuple[float, float]) -> np.ndarray:
        return (centers >= bounds[0]) & (centers < bounds[1])

    roi_mask = mask(roi_bounds)
    side_mask = mask(left_bounds) | mask(right_bounds)
    roi_bins = int(np.count_nonzero(roi_mask))
    side_bins = int(np.count_nonzero(side_mask))
    if roi_bins < 3 or side_bins < 4:
        raise ValueError("energy grid does not cover enough ROI and sideband bins")

    gross = float(values[roi_mask].sum())
    side = float(values[side_mask].sum())
    scale = roi_bins / side_bins
    background = scale * side
    net = gross - background
    variance = max(gross + scale * scale * side, 0.0)
    background_variance = max(background + scale * scale * side, 0.0)

    normal = NormalDist()
    k_alpha = normal.inv_cdf(1.0 - false_positive_probability)
    k_beta = normal.inv_cdf(1.0 - false_negative_probability)
    decision_counts = k_alpha * sqrt(background_variance)

    # Solve Ld = Lc + k_beta * sqrt(V0 + Ld) for non-negative Ld.
    root = (k_beta + sqrt(k_beta * k_beta + 4.0 * (background_variance + decision_counts))) / 2.0
    detection_counts = decision_counts + k_beta * root

    return RoiEstimate(
        estimated_cps=net / live_time_s,
        standard_uncertainty_cps=sqrt(variance) / live_time_s,
        decision_threshold_cps=decision_counts / live_time_s,
        detection_limit_cps=detection_counts / live_time_s,
        detected=net > decision_counts,
        gross_counts=gross,
        background_counts=background,
        sideband_counts=side,
        roi_start_kev=roi_bounds[0],
        roi_end_kev=roi_bounds[1],
        left_sideband_kev=left_bounds,
        right_sideband_kev=right_bounds,
    )
