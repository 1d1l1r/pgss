from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt
from statistics import NormalDist

import numpy as np
from scipy.optimize import least_squares
from scipy.special import ndtr

from pgss.domain import CalibrationCoefficients

from .calibration import CS137_ENERGY_KEV


@dataclass(frozen=True, slots=True)
class NativeSpectrumInput:
    counts: Sequence[int]
    live_time_s: float
    calibration: CalibrationCoefficients
    measurement_id: str | None = None


@dataclass(frozen=True, slots=True)
class Cs137PoissonFit:
    estimated_cps: float
    standard_uncertainty_cps: float
    decision_threshold_cps: float
    detection_limit_cps: float
    detected: bool
    likelihood_ratio_q0: float
    significance_sigma: float
    centroid_energy_kev: float
    centroid_shift_kev: float
    fwhm_kev: float
    fitted_peak_counts: float
    gross_counts: float
    fitted_background_counts: float
    reduced_deviance: float
    fit_start_kev: float
    fit_end_kev: float
    support_count: int
    background_cps_per_kev: tuple[float, ...]
    background_log_slopes: tuple[float, ...]
    converged: bool


def _poisson_deviance_residual(observed: np.ndarray, expected: np.ndarray) -> np.ndarray:
    expected = np.clip(expected, 1e-12, None)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(observed > 0, observed * np.log(observed / expected), 0.0)
    deviance = 2.0 * (term - (observed - expected))
    return np.sign(observed - expected) * np.sqrt(np.clip(deviance, 0.0, None))


def fit_cs137_poisson_window(
    spectra: Sequence[NativeSpectrumInput],
    *,
    fwhm_kev: float,
    energy_kev: float = CS137_ENERGY_KEV,
    false_positive_probability: float = 0.05,
    false_negative_probability: float = 0.05,
    initial_cps: float | None = None,
) -> Cs137PoissonFit:
    """Jointly fit a Cs-137 peak to low-count spectra in their native channels.

    The support spectra share a positive log-linear continuum rate, a
    non-negative peak rate and a small centroid correction. Live time remains
    spectrum-specific. Keeping four fit parameters independent of window size
    makes wide neighbour windows tractable while observed counts stay in their
    native channels and are never interpolated or rebinned.
    """

    if not spectra:
        raise ValueError("at least one spectrum is required")
    if fwhm_kev <= 0 or energy_kev <= 0:
        raise ValueError("energy and FWHM must be positive")
    if not 0 < false_positive_probability < 0.5:
        raise ValueError("false-positive probability must be between 0 and 0.5")
    if not 0 < false_negative_probability < 0.5:
        raise ValueError("false-negative probability must be between 0 and 0.5")

    sigma_kev = fwhm_kev / 2.354820045
    fit_start = energy_kev - 5.0 * fwhm_kev
    fit_end = energy_kev + 5.0 * fwhm_kev
    prepared: list[dict[str, np.ndarray | float]] = []
    background_initial: list[float] = []
    total_live_time = 0.0

    for spectrum in spectra:
        values = np.asarray(spectrum.counts, dtype=float)
        if values.ndim != 1 or values.size < 256 or np.any(values < 0):
            raise ValueError("each spectrum must contain non-negative channel counts")
        if spectrum.live_time_s <= 0:
            raise ValueError("live time must be positive")
        channel_edges = np.arange(values.size + 1, dtype=float) - 0.5
        energy_edges = np.asarray(
            [spectrum.calibration.energy(channel) for channel in channel_edges],
            dtype=float,
        )
        if np.any(np.diff(energy_edges) <= 0):
            raise ValueError("calibration must be monotonic")
        centers = (energy_edges[:-1] + energy_edges[1:]) / 2.0
        mask = (centers >= fit_start) & (centers <= fit_end)
        if np.count_nonzero(mask) < 16:
            raise ValueError("calibrated spectrum does not cover the Cs-137 fit range")
        selected_counts = values[mask]
        selected_low = energy_edges[:-1][mask]
        selected_high = energy_edges[1:][mask]
        widths = selected_high - selected_low
        scaled_energy = ((selected_low + selected_high) / 2.0 - energy_kev) / fwhm_kev
        background_rate = max(
            float(np.median(selected_counts / spectrum.live_time_s / widths)),
            1e-8,
        )
        background_initial.append(background_rate)
        prepared.append(
            {
                "observed": selected_counts,
                "low": selected_low,
                "high": selected_high,
                "width": widths,
                "scaled": scaled_energy,
                "live": float(spectrum.live_time_s),
            }
        )
        total_live_time += float(spectrum.live_time_s)

    def expected_for(
        item: dict[str, np.ndarray | float],
        signal_cps: float,
        centroid_shift: float,
        log_background: float,
        background_slope: float,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        low = np.asarray(item["low"])
        high = np.asarray(item["high"])
        width = np.asarray(item["width"])
        scaled = np.asarray(item["scaled"])
        live = float(item["live"])
        peak_probability = ndtr((high - energy_kev - centroid_shift) / sigma_kev) - ndtr(
            (low - energy_kev - centroid_shift) / sigma_kev
        )
        background = live * width * np.exp(log_background + background_slope * scaled)
        peak = live * signal_cps * peak_probability
        return np.clip(background + peak, 1e-12, None), background, peak

    shared_initial = np.array([float(np.log(np.median(background_initial))), 0.0])

    def null_residual(params: np.ndarray) -> np.ndarray:
        residuals: list[np.ndarray] = []
        for item in prepared:
            expected, _background, _peak = expected_for(item, 0.0, 0.0, params[0], params[1])
            residuals.append(_poisson_deviance_residual(np.asarray(item["observed"]), expected))
        return np.concatenate(residuals)

    nuisance_lower = np.array([-20.0, -0.6])
    nuisance_upper = np.array([20.0, 0.6])
    null_result = least_squares(
        null_residual,
        shared_initial,
        bounds=(nuisance_lower, nuisance_upper),
        method="trf",
        max_nfev=500,
    )
    if not null_result.success:
        raise ValueError(f"background-only fit failed: {null_result.message}")

    observed_rate = sum(float(np.sum(item["observed"])) for item in prepared) / total_live_time
    signal0 = max(0.0, float(initial_cps or 0.0))
    signal_upper = max(100.0, observed_rate * 3.0, signal0 * 5.0 + 10.0)
    centroid_limit = max(3.0, 0.75 * fwhm_kev)
    centroid_prior_sigma = max(1.0, 0.35 * fwhm_kev)
    full_initial = np.r_[signal0, 0.0, null_result.x]
    full_lower = np.r_[0.0, -centroid_limit, nuisance_lower]
    full_upper = np.r_[signal_upper, centroid_limit, nuisance_upper]

    def full_residual(params: np.ndarray, *, include_prior: bool = True) -> np.ndarray:
        signal_cps, centroid_shift = params[:2]
        residuals: list[np.ndarray] = []
        for item in prepared:
            expected, _background, _peak = expected_for(
                item,
                signal_cps,
                centroid_shift,
                params[2],
                params[3],
            )
            residuals.append(_poisson_deviance_residual(np.asarray(item["observed"]), expected))
        joined = np.concatenate(residuals)
        if include_prior:
            joined = np.r_[joined, centroid_shift / centroid_prior_sigma]
        return joined

    full_result = least_squares(
        full_residual,
        full_initial,
        bounds=(full_lower, full_upper),
        method="trf",
        max_nfev=1000,
    )
    if not full_result.success:
        raise ValueError(f"Cs-137 Poisson fit failed: {full_result.message}")

    signal_cps = float(full_result.x[0])
    centroid_shift = float(full_result.x[1])
    data_residual = full_residual(full_result.x, include_prior=False)
    null_data_residual = null_residual(null_result.x)
    full_deviance = float(np.dot(data_residual, data_residual))
    null_deviance = float(np.dot(null_data_residual, null_data_residual))
    q0 = max(0.0, null_deviance - full_deviance)
    dof = max(1, data_residual.size - full_result.x.size)
    reduced_deviance = full_deviance / dof

    uncertainty = float("nan")
    if full_result.jac.size:
        try:
            covariance = np.linalg.pinv(full_result.jac.T @ full_result.jac)
            uncertainty = sqrt(max(float(covariance[0, 0]), 0.0))
        except np.linalg.LinAlgError:
            pass
    if not np.isfinite(uncertainty) or uncertainty <= 0:
        uncertainty = sqrt(max(signal_cps * total_live_time, 1.0)) / total_live_time

    normal = NormalDist()
    k_alpha = normal.inv_cdf(1.0 - false_positive_probability)
    k_beta = normal.inv_cdf(1.0 - false_negative_probability)
    decision_threshold = k_alpha * uncertainty
    detection_limit = (k_alpha + k_beta) * uncertainty
    detected = q0 > k_alpha * k_alpha and signal_cps > 0.0

    gross_counts = 0.0
    background_counts = 0.0
    background_rates: list[float] = []
    background_slopes: list[float] = []
    log_background = float(full_result.x[2])
    background_slope = float(full_result.x[3])
    for item in prepared:
        _expected, background, _peak = expected_for(
            item, signal_cps, centroid_shift, log_background, background_slope
        )
        centers = (np.asarray(item["low"]) + np.asarray(item["high"])) / 2.0
        peak_mask = np.abs(centers - energy_kev - centroid_shift) <= 1.5 * fwhm_kev
        gross_counts += float(np.sum(np.asarray(item["observed"])[peak_mask]))
        background_counts += float(np.sum(background[peak_mask]))
        background_rates.append(float(np.exp(log_background)))
        background_slopes.append(background_slope)

    return Cs137PoissonFit(
        estimated_cps=signal_cps,
        standard_uncertainty_cps=uncertainty,
        decision_threshold_cps=decision_threshold,
        detection_limit_cps=detection_limit,
        detected=detected,
        likelihood_ratio_q0=q0,
        significance_sigma=sqrt(q0),
        centroid_energy_kev=energy_kev + centroid_shift,
        centroid_shift_kev=centroid_shift,
        fwhm_kev=fwhm_kev,
        fitted_peak_counts=signal_cps * total_live_time,
        gross_counts=gross_counts,
        fitted_background_counts=background_counts,
        reduced_deviance=reduced_deviance,
        fit_start_kev=fit_start,
        fit_end_kev=fit_end,
        support_count=len(prepared),
        background_cps_per_kev=tuple(background_rates),
        background_log_slopes=tuple(background_slopes),
        converged=bool(full_result.success),
    )
