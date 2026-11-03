from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from typing import Sequence

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import least_squares
from scipy.signal import find_peaks


CS137_ENERGY_KEV = 661.657


@dataclass(frozen=True, slots=True)
class PeakFit:
    centroid_channel: float
    centroid_std_channel: float | None
    sigma_channel: float
    fwhm_channel: float
    amplitude_counts: float
    background_at_centroid: float
    reduced_deviance: float
    slope_kev_per_channel_zero_fixed: float
    fit_start_channel: int
    fit_end_channel: int


def _poisson_deviance_residual(observed: np.ndarray, expected: np.ndarray) -> np.ndarray:
    expected = np.clip(expected, 1e-9, None)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(observed > 0, observed * np.log(observed / expected), 0.0)
    deviance = 2.0 * (term - (observed - expected))
    return np.sign(observed - expected) * np.sqrt(np.clip(deviance, 0.0, None))


def fit_cs137_calibration(
    counts: Sequence[int],
    *,
    energy_kev: float = CS137_ENERGY_KEV,
    plausible_gain_kev_per_channel: tuple[float, float] = (1.6, 3.1),
) -> PeakFit:
    """Fit the Cs-137 photopeak without trusting calibration stored in the file.

    The result updates gain with zero fixed. Offset/non-linearity must be supplied by
    a detector model or a second energy anchor in later calibration stages.
    """

    y_all = np.asarray(counts, dtype=float)
    if y_all.ndim != 1 or y_all.size < 256:
        raise ValueError("A one-dimensional spectrum with at least 256 channels is required")
    low_gain, high_gain = plausible_gain_kev_per_channel
    if not 0 < low_gain < high_gain:
        raise ValueError("Invalid plausible gain range")

    search_start = max(5, int(energy_kev / high_gain))
    search_end = min(y_all.size - 5, int(energy_kev / low_gain) + 1)
    smooth = gaussian_filter1d(y_all, sigma=1.2)
    region = smooth[search_start:search_end]
    prominence = max(3.0, float(np.sqrt(max(np.median(region), 1.0)) * 3.0))
    peaks, properties = find_peaks(region, prominence=prominence, distance=4)
    if peaks.size == 0:
        raise ValueError("Cs-137 candidate peak was not found")

    # Calibration spectra may contain a steep Compton continuum. Prefer a narrow,
    # prominent peak and mildly favor the instrument's observed 2.0..2.6 keV/ch range.
    candidates = peaks + search_start
    prominences = properties["prominences"]
    gains = energy_kev / candidates
    gain_prior = np.exp(-0.5 * ((gains - 2.3) / 0.45) ** 2)
    score = prominences * (0.4 + 0.6 * gain_prior)
    center0 = int(candidates[int(np.argmax(score))])

    half_width = max(10, min(24, int(round(center0 * 0.055))))
    fit_start = max(0, center0 - half_width)
    fit_end = min(y_all.size, center0 + half_width + 1)
    x = np.arange(fit_start, fit_end, dtype=float)
    y = y_all[fit_start:fit_end]
    x0 = float(center0)

    edge_count = max(3, len(y) // 6)
    background0 = max(0.0, float(np.median(np.r_[y[:edge_count], y[-edge_count:]])))
    amplitude0 = max(1.0, float(y.max() - background0))
    initial = np.array([amplitude0, x0, 2.5, background0, 0.0], dtype=float)
    lower = np.array([0.0, center0 - 5.0, 0.5, 0.0, -np.inf])
    upper = np.array([np.inf, center0 + 5.0, 12.0, np.inf, np.inf])

    def model(params: np.ndarray) -> np.ndarray:
        amplitude, centroid, sigma, intercept, slope = params
        gaussian = amplitude * np.exp(-0.5 * ((x - centroid) / sigma) ** 2)
        return np.clip(intercept + slope * (x - centroid) + gaussian, 1e-9, None)

    result = least_squares(
        lambda params: _poisson_deviance_residual(y, model(params)),
        initial,
        bounds=(lower, upper),
        method="trf",
    )
    if not result.success:
        raise ValueError(f"Cs-137 peak fit failed: {result.message}")

    amplitude, centroid, sigma, intercept, _slope = result.x
    residuals = _poisson_deviance_residual(y, model(result.x))
    dof = max(1, len(y) - len(result.x))
    reduced_deviance = float(np.dot(residuals, residuals) / dof)

    centroid_std = None
    if result.jac.size:
        try:
            covariance = np.linalg.inv(result.jac.T @ result.jac) * reduced_deviance
            centroid_std = sqrt(max(float(covariance[1, 1]), 0.0))
        except np.linalg.LinAlgError:
            pass

    return PeakFit(
        centroid_channel=float(centroid),
        centroid_std_channel=centroid_std,
        sigma_channel=float(sigma),
        fwhm_channel=float(2.354820045 * sigma),
        amplitude_counts=float(amplitude),
        background_at_centroid=float(intercept),
        reduced_deviance=reduced_deviance,
        slope_kev_per_channel_zero_fixed=float(energy_kev / centroid),
        fit_start_channel=fit_start,
        fit_end_channel=fit_end - 1,
    )
