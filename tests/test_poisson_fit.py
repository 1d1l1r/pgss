from __future__ import annotations

import unittest

import numpy as np
from scipy.special import ndtr

from pgss.analysis import NativeSpectrumInput, fit_cs137_poisson_window
from pgss.domain import CalibrationCoefficients


def simulated_spectrum(
    rng: np.random.Generator,
    *,
    signal_cps: float,
    live_time_s: float,
    calibration: CalibrationCoefficients,
    fwhm_kev: float = 14.0,
    background_cps_per_kev: float = 0.16,
) -> np.ndarray:
    channel_edges = np.arange(1025, dtype=float) - 0.5
    energy_edges = np.asarray([calibration.energy(channel) for channel in channel_edges])
    widths = np.diff(energy_edges)
    sigma = fwhm_kev / 2.354820045
    peak_probability = ndtr((energy_edges[1:] - 661.657) / sigma) - ndtr(
        (energy_edges[:-1] - 661.657) / sigma
    )
    expected = live_time_s * (background_cps_per_kev * widths + signal_cps * peak_probability)
    return rng.poisson(expected)


class PoissonFitTests(unittest.TestCase):
    def test_joint_native_channel_fit_recovers_signal_across_gain_drift(self) -> None:
        rng = np.random.default_rng(1729)
        calibrations = [
            CalibrationCoefficients(zero_kev=0.0, slope_kev_per_channel=2.28),
            CalibrationCoefficients(zero_kev=1.1, slope_kev_per_channel=2.31),
            CalibrationCoefficients(zero_kev=-0.8, slope_kev_per_channel=2.34),
        ]
        spectra = [
            NativeSpectrumInput(
                counts=simulated_spectrum(
                    rng,
                    signal_cps=18.0,
                    live_time_s=10.0,
                    calibration=calibration,
                ),
                live_time_s=10.0,
                calibration=calibration,
            )
            for calibration in calibrations
        ]

        result = fit_cs137_poisson_window(spectra, fwhm_kev=14.0)

        self.assertAlmostEqual(result.estimated_cps, 18.0, delta=3.0)
        self.assertTrue(result.detected)
        self.assertGreater(result.significance_sigma, 1.644)
        self.assertAlmostEqual(result.centroid_energy_kev, 661.657, delta=3.0)
        self.assertEqual(result.support_count, 3)

    def test_background_only_is_not_reported_as_detection(self) -> None:
        rng = np.random.default_rng(84)
        calibration = CalibrationCoefficients(zero_kev=0.0, slope_kev_per_channel=2.3)
        spectrum = NativeSpectrumInput(
            counts=simulated_spectrum(
                rng,
                signal_cps=0.0,
                live_time_s=30.0,
                calibration=calibration,
            ),
            live_time_s=30.0,
            calibration=calibration,
        )

        result = fit_cs137_poisson_window([spectrum], fwhm_kev=14.0)

        self.assertFalse(result.detected)
        self.assertLess(result.significance_sigma, 1.645)
        self.assertGreaterEqual(result.estimated_cps, 0.0)
        self.assertGreater(result.detection_limit_cps, result.decision_threshold_cps)


if __name__ == "__main__":
    unittest.main()
