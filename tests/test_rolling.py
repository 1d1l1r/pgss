from __future__ import annotations

import unittest
from datetime import datetime, timedelta

import numpy as np

from pgss.analysis import WindowInput, centered_rolling_spectra, rebin_counts_to_energy
from pgss.domain import CalibrationCoefficients


class RollingTests(unittest.TestCase):
    def test_rebin_conserves_counts_on_covering_grid(self) -> None:
        counts = np.array([0, 2, 10, 4, 0], dtype=float)
        calibration = CalibrationCoefficients(zero_kev=0, slope_kev_per_channel=2)
        target_edges = np.arange(-1, 11, 1, dtype=float)
        rebinned = rebin_counts_to_energy(counts, calibration, target_edges)
        self.assertAlmostEqual(float(rebinned.sum()), float(counts.sum()), places=9)

    def test_centered_window_uses_total_live_time_and_breaks_at_gap(self) -> None:
        start = datetime(2026, 6, 6, 8, 0, 0)
        records = [
            WindowInput(str(i), start + timedelta(seconds=14 * i), 9.9, np.array([i, 1.0]))
            for i in range(5)
        ]
        records.append(WindowInput("5", start + timedelta(minutes=10), 9.8, np.array([5.0, 1.0])))
        output = centered_rolling_spectra(records, window_size=5, max_adjacent_gap_s=30)
        self.assertEqual(output[2].support_measurement_ids, ("0", "1", "2", "3", "4"))
        self.assertAlmostEqual(output[2].summed_live_time_s, 49.5)
        self.assertEqual(output[-1].support_measurement_ids, ("5",))
        np.testing.assert_array_equal(output[-1].summed_counts, np.array([5.0, 1.0]))


if __name__ == "__main__":
    unittest.main()
