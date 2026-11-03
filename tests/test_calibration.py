from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np

from pgss.analysis import fit_cs137_calibration, fit_intrinsic_lanthanum_calibration
from pgss.domain import FileRole
from pgss.ingest import parse_spectrum, preview_single_sector

ROOT = Path(__file__).resolve().parents[1]
CAL = ROOT / "SAMPLE" / "Files" / "Sectors" / "101-X10" / "Cal"


@unittest.skipUnless(CAL.is_dir(), "Local SAMPLE fixtures are not included in the repository")
class CalibrationTests(unittest.TestCase):
    def test_all_sample_calibrations_find_cs137_near_observed_channel(self) -> None:
        paths = sorted(CAL.glob("*.csv"))
        self.assertEqual(len(paths), 3)
        for path in paths:
            with self.subTest(path=path.name):
                record = parse_spectrum(path)
                fit = fit_cs137_calibration(record.counts)
                self.assertGreater(fit.centroid_channel, 275)
                self.assertLess(fit.centroid_channel, 300)
                self.assertGreater(fit.slope_kev_per_channel_zero_fixed, 2.2)
                self.assertLess(fit.slope_kev_per_channel_zero_fixed, 2.4)
                self.assertGreater(fit.amplitude_counts, 10)

    def test_intrinsic_lanthanum_references_recover_cs137_region(self) -> None:
        preview = preview_single_sector(CAL.parent, detector_id="ORTEC-10")
        measurements = [record for record in preview.files if record.role == FileRole.MEASUREMENT]
        summed = np.sum([record.counts for record in measurements[:30]], axis=0)

        fit = fit_intrinsic_lanthanum_calibration(summed)

        self.assertGreater(fit.low_peak.centroid_channel, 10)
        self.assertLess(fit.low_peak.centroid_channel, 25)
        self.assertGreater(fit.high_peak.centroid_channel, 600)
        self.assertLess(fit.high_peak.centroid_channel, 660)
        self.assertGreater(fit.slope_kev_per_channel, 2.2)
        self.assertLess(fit.slope_kev_per_channel, 2.4)
        cs137_energy = fit.zero_kev + fit.slope_kev_per_channel * 286
        self.assertAlmostEqual(cs137_energy, 661.657, delta=12.0)


if __name__ == "__main__":
    unittest.main()
