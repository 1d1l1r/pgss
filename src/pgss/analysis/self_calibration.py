from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import least_squares
from scipy.signal import find_peaks

LA_LOW_REFERENCE_KEV = 36.4
# Historical effective high-energy feature used by these detector assemblies.
# It contains the intrinsic La-138 region and coincident X-ray contribution;
# therefore it is an instrument reference, not a claim of a single nuclear line.
LA_HIGH_EFFECTIVE_KEV = 1465.0


@dataclass(frozen=True, slots=True)
class LocalPeakFit:
    centroid_channel: float
    centroid_std_channel: float | None
    sigma_channel: float
    amplitude_counts: float
    reduced_deviance: float
    fit_start_channel: int
    fit_end_channel: int


@dataclass(frozen=True, slots=True)
class LanthanumCalibrationFit:
    zero_kev: float
    slope_kev_per_channel: float
    low_reference_kev: float
    high_reference_kev: float
    low_peak: LocalPeakFit
    high_peak: LocalPeakFit


def _poisson_residual(observed: np.ndarray, expected: np.ndarray) -> np.ndarray:
    expected = np.clip(expected, 1e-9, None)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(observed > 0, observed * np.log(observed / expected), 0.0)
    deviance = 2.0 * (term - (observed - expected))
    return np.sign(observed - expected) * np.sqrt(np.clip(deviance, 0.0, None))


def _fit_local_peak(counts: np.ndarray, center: int, half_width: int) -> LocalPeakFit:
    start = max(0, center - half_width)
    end = min(counts.size, center + half_width + 1)
    x = np.arange(start, end, dtype=float)
    y = counts[start:end]
    edge_count = max(2, len(y) // 5)
    background = max(0.0, float(np.median(np.r_[y[:edge_count], y[-edge_count:]])))
    initial = np.array([max(1.0, float(y.max() - background)), float(center), 2.5, background, 0.0])
    lower = np.array([0.0, center - half_width / 2, 0.4, 0.0, -np.inf])
    upper = np.array([np.inf, center + half_width / 2, half_width / 2, np.inf, np.inf])

    def model(parameters: np.ndarray) -> np.ndarray:
        amplitude, centroid, sigma, intercept, slope = parameters
        peak = amplitude * np.exp(-0.5 * ((x - centroid) / sigma) ** 2)
        return np.clip(intercept + slope * (x - centroid) + peak, 1e-9, None)

    result = least_squares(
        lambda parameters: _poisson_residual(y, model(parameters)),
        initial,
        bounds=(lower, upper),
        method="trf",
    )
    if not result.success:
        raise ValueError(f"intrinsic reference peak fit failed: {result.message}")
    residual = _poisson_residual(y, model(result.x))
    reduced_deviance = float(np.dot(residual, residual) / max(1, len(y) - len(result.x)))
    centroid_std = None
    if result.jac.size:
        try:
            covariance = np.linalg.inv(result.jac.T @ result.jac) * reduced_deviance
            centroid_std = sqrt(max(float(covariance[1, 1]), 0.0))
        except np.linalg.LinAlgError:
            pass
    return LocalPeakFit(
        centroid_channel=float(result.x[1]),
        centroid_std_channel=centroid_std,
        sigma_channel=float(result.x[2]),
        amplitude_counts=float(result.x[0]),
        reduced_deviance=reduced_deviance,
        fit_start_channel=start,
        fit_end_channel=end - 1,
    )


def fit_intrinsic_lanthanum_calibration(
    counts: Sequence[int] | np.ndarray,
) -> LanthanumCalibrationFit:
    """Fit the two intrinsic references historically used by these LaBr3 systems."""

    values = np.asarray(counts, dtype=float)
    if values.ndim != 1 or values.size < 800 or np.any(values < 0):
        raise ValueError("a non-negative 1024-channel spectrum is required")

    smooth = gaussian_filter1d(values, sigma=1.5)
    high_start = max(50, int(LA_HIGH_EFFECTIVE_KEV / 2.8))
    high_end = min(values.size - 10, int(LA_HIGH_EFFECTIVE_KEV / 1.8) + 1)
    high_region = smooth[high_start:high_end]
    prominence = max(3.0, 3.0 * sqrt(max(float(np.median(high_region)), 1.0)))
    high_candidates, properties = find_peaks(high_region, prominence=prominence, distance=6)
    if high_candidates.size == 0:
        raise ValueError("intrinsic high-energy lanthanum reference was not found")
    high_channels = high_candidates + high_start
    candidate_gains = LA_HIGH_EFFECTIVE_KEV / high_channels
    gain_prior = np.exp(-0.5 * ((candidate_gains - 2.3) / 0.35) ** 2)
    high_center = int(high_channels[int(np.argmax(properties["prominences"] * (0.25 + 0.75 * gain_prior)))])
    high_fit = _fit_local_peak(values, high_center, 18)

    predicted_low = high_fit.centroid_channel * LA_LOW_REFERENCE_KEV / LA_HIGH_EFFECTIVE_KEV
    low_start = max(3, int(predicted_low - 12))
    low_end = min(60, int(predicted_low + 14))
    low_region = gaussian_filter1d(values[low_start:low_end], sigma=1.0)
    low_candidates, low_properties = find_peaks(low_region, prominence=max(2.0, sqrt(max(float(np.median(low_region)), 1.0))))
    if low_candidates.size == 0:
        raise ValueError("intrinsic low-energy lanthanum reference was not found")
    low_channels = low_candidates + low_start
    position_prior = np.exp(-0.5 * ((low_channels - predicted_low) / 5.0) ** 2)
    low_center = int(low_channels[int(np.argmax(low_properties["prominences"] * position_prior))])
    low_fit = _fit_local_peak(values, low_center, 7)

    channel_span = high_fit.centroid_channel - low_fit.centroid_channel
    if channel_span <= 100:
        raise ValueError("intrinsic reference peaks are not sufficiently separated")
    slope = (LA_HIGH_EFFECTIVE_KEV - LA_LOW_REFERENCE_KEV) / channel_span
    zero = LA_LOW_REFERENCE_KEV - slope * low_fit.centroid_channel
    if not 1.6 <= slope <= 3.1 or not -150.0 <= zero <= 150.0:
        raise ValueError("intrinsic calibration coefficients are implausible")
    return LanthanumCalibrationFit(
        zero_kev=zero,
        slope_kev_per_channel=slope,
        low_reference_kev=LA_LOW_REFERENCE_KEV,
        high_reference_kev=LA_HIGH_EFFECTIVE_KEV,
        low_peak=low_fit,
        high_peak=high_fit,
    )
