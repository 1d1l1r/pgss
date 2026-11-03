from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pgss.domain import FileRole, SpectrumFormat
from pgss.ingest import parse_spectrum, preview_multi_sector, preview_single_sector


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "SAMPLE" / "Files"


@unittest.skipUnless(SAMPLE.is_dir(), "Local SAMPLE fixtures are not included in the repository")
class IngestTests(unittest.TestCase):
    def test_direct_chn_parser_preserves_all_channels(self) -> None:
        record = parse_spectrum(SAMPLE / "0 см.Chn")
        self.assertEqual(record.format, SpectrumFormat.ORTEC_CHN)
        self.assertEqual(len(record.counts), 1024)
        self.assertEqual(record.total_counts, 15322)
        self.assertAlmostEqual(record.live_time_s, 29.94)
        self.assertAlmostEqual(record.real_time_s or 0, 30.0)
        self.assertAlmostEqual(record.reported_calibration.slope_kev_per_channel, 2.389892, places=5)
        self.assertEqual(record.counts[-1], 1)

    def test_legacy_csv_is_marked_as_corrupt_conversion(self) -> None:
        record = parse_spectrum(SAMPLE / "0 см.csv")
        self.assertEqual(record.format, SpectrumFormat.LEGACY_CHN_CSV)
        self.assertIn("LEGACY_CHN_CONVERTER_CHANNEL_SHIFT", record.qc_flags)
        self.assertIn("LEGACY_CHN_LAST_CHANNEL_CORRUPT", record.qc_flags)

    def test_field_csv_parses_coordinates_and_total(self) -> None:
        path = SAMPLE / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
        record = parse_spectrum(path)
        self.assertEqual(record.format, SpectrumFormat.FIELD_CSV)
        self.assertEqual(record.total_counts, 15199)
        self.assertEqual(record.total_counts_reported, 15199)
        self.assertAlmostEqual(record.live_time_s, 9.94)
        self.assertIsNotNone(record.location)
        assert record.location is not None
        self.assertAlmostEqual(record.location.latitude, 49 + 55.4677 / 60)
        self.assertAlmostEqual(record.location.longitude, 77 + 44.9022 / 60)

    def test_calibration_csv_may_omit_untrusted_reported_slope(self) -> None:
        source = SAMPLE / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
        lines = source.read_text(encoding="cp1251").splitlines()
        metadata = lines[1025].split(";")
        metadata[2] = ""
        lines[1025] = ";".join(metadata)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Cal_test.csv"
            path.write_text("\n".join(lines), encoding="utf-8")
            record = parse_spectrum(path)
        self.assertEqual(record.role, FileRole.CALIBRATION)
        self.assertEqual(record.reported_calibration.slope_kev_per_channel, 0.0)
        self.assertIn("REPORTED_CALIBRATION_MISSING", record.qc_flags)

    def test_sector_preview_excludes_logs_and_keeps_calibration(self) -> None:
        preview = preview_single_sector(SAMPLE / "Sectors" / "101-X10", detector_id="ORTEC-12")
        self.assertEqual(preview.measurement_files, 277)
        self.assertEqual(preview.calibration_files, 3)
        self.assertEqual(preview.log_files, 3)
        self.assertFalse(preview.parse_errors)
        self.assertEqual(
            sum(record.role == FileRole.CALIBRATION for record in preview.files),
            3,
        )

    def test_labr_and_ortec_detector_aliases_do_not_create_false_conflict(self) -> None:
        preview = preview_single_sector(
            SAMPLE,
            detector_id="ORTEC-10",
        )
        matching = [
            record
            for record in preview.files
            if record.filename_claims.detector == "Labr-10"
        ]
        self.assertTrue(matching)
        self.assertTrue(
            all("FILENAME_DETECTOR_CONFLICT" not in record.qc_flags for record in matching)
        )

    def test_broken_spectra_are_excluded_without_blocking_valid_sector(self) -> None:
        source = SAMPLE / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / source.name).write_bytes(source.read_bytes())
            (folder / "broken.csv").write_text("not a spectrum", encoding="utf-8")
            lines = source.read_text(encoding="cp1251").splitlines()
            metadata = lines[1025].split(";")
            metadata[0] = "0"
            lines[1025] = ";".join(metadata)
            (folder / "zero-live-time.csv").write_text("\n".join(lines), encoding="cp1251")
            preview = preview_single_sector(folder, detector_id="ORTEC-10")
        self.assertEqual(preview.measurement_files, 1)
        self.assertEqual(len(preview.excluded_files), 2)
        self.assertFalse(preview.parse_errors)
        self.assertEqual(preview.status, "warning")
        self.assertEqual(
            {item.code for item in preview.excluded_files},
            {"SPECTRUM_PARSE_FAILED", "NON_POSITIVE_LIVE_TIME"},
        )

    def test_multi_sector_discovers_sectors_below_grouping_directories(self) -> None:
        source = SAMPLE / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for relative_path in (
                Path("group-a") / "sector-101" / "first.csv",
                Path("group-a") / "sector-101" / "sector-101" / "nested.csv",
                Path("group-b") / "sector-102" / "second.csv",
            ):
                target = root / relative_path
                target.parent.mkdir(parents=True)
                target.write_bytes(source.read_bytes())
            cal_folder = root / "group-a" / "sector-101" / "Cal"
            cal_folder.mkdir()
            (cal_folder / "calibration.csv").write_bytes(source.read_bytes())

            previews = preview_multi_sector(root, detector_id="ORTEC-10")

        self.assertEqual(
            [preview.source_key for preview in previews],
            ["group-a/sector-101", "group-b/sector-102"],
        )
        self.assertEqual(
            [preview.proposed_sector for preview in previews],
            ["sector-101", "sector-102"],
        )
        self.assertEqual(
            [preview.measurement_files for preview in previews],
            [2, 1],
        )


if __name__ == "__main__":
    unittest.main()
