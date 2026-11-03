from __future__ import annotations

import unittest

import numpy as np

from pgss.analysis import estimate_peak_roi_cps


class DetectionTests(unittest.TestCase):
    def test_equal_local_continuum_has_zero_net_cps(self) -> None:
        edges = np.arange(0.0, 901.0, 1.0)
        counts = np.full(edges.size - 1, 10.0)

        result = estimate_peak_roi_cps(
            counts,
            edges,
            live_time_s=10.0,
            energy_kev=661.657,
            fwhm_kev=14.0,
        )

        self.assertAlmostEqual(result.estimated_cps, 0.0)
        self.assertFalse(result.detected)
        self.assertGreater(result.standard_uncertainty_cps, 0.0)
        self.assertGreater(result.detection_limit_cps, result.decision_threshold_cps)

    def test_peak_excess_is_reported_as_net_cps(self) -> None:
        edges = np.arange(0.0, 901.0, 1.0)
        centers = (edges[:-1] + edges[1:]) / 2.0
        counts = np.full(edges.size - 1, 10.0)
        roi = (centers >= 661.657 - 21.0) & (centers < 661.657 + 21.0)
        counts[roi] += 10.0

        result = estimate_peak_roi_cps(
            counts,
            edges,
            live_time_s=10.0,
            energy_kev=661.657,
            fwhm_kev=14.0,
        )

        self.assertAlmostEqual(result.estimated_cps, np.count_nonzero(roi), places=8)
        self.assertTrue(result.detected)


if __name__ == "__main__":
    unittest.main()
