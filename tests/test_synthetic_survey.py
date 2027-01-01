"""Exercise the public example without local field files, mail or a database."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from examples.synthetic_survey import CAL_FILE, FIELD_FILE, GAIN, SIGNAL_CPS, generate
from pgss.analysis import NativeSpectrumInput, fit_cs137_calibration, fit_cs137_poisson_window
from pgss.domain import CalibrationCoefficients, FileRole
from pgss.ingest import parse_spectrum, preview_single_sector


class SyntheticSurveyTests(TestCase):
    def test_calibration_and_field_estimate(self):
        with TemporaryDirectory() as root:
            folder = Path(root) / "sector"
            generate(folder)
            preview = preview_single_sector(folder)
            self.assertEqual(preview.status, "ready")
            self.assertEqual((preview.measurement_files, preview.calibration_files), (1, 1))
            cal = parse_spectrum(folder / CAL_FILE)
            field = parse_spectrum(folder / FIELD_FILE)
            self.assertEqual(cal.role, FileRole.CALIBRATION)
            self.assertEqual(field.role, FileRole.MEASUREMENT)
            self.assertEqual(len(cal.counts), 1024)
            self.assertEqual(field.total_counts, field.total_counts_reported)
            self.assertEqual(field.qc_flags, [])
            self.assertEqual((cal.live_time_s, field.live_time_s), (30, 30))
            fit = fit_cs137_calibration(cal.counts)
            gain = fit.slope_kev_per_channel_zero_fixed
            self.assertAlmostEqual(gain, GAIN, delta=0.01)
            result = fit_cs137_poisson_window(
                [
                    NativeSpectrumInput(
                        field.counts,
                        field.live_time_s,
                        CalibrationCoefficients(slope_kev_per_channel=gain),
                    )
                ],
                fwhm_kev=fit.fwhm_channel * gain,
            )
            self.assertTrue(result.converged and result.detected)
            self.assertGreater(result.standard_uncertainty_cps, 0.0)
            self.assertAlmostEqual(result.estimated_cps, SIGNAL_CPS, delta=3.0)

    def test_existing_folder_is_untouched(self):
        with TemporaryDirectory() as root:
            with self.assertRaises(FileExistsError):
                generate(Path(root))
            self.assertEqual(list(Path(root).iterdir()), [])
