from __future__ import annotations

import unittest
from unittest.mock import MagicMock
from uuid import uuid4

from pgss.web.exporter import _mapping_values, _repair_gis_coordinates, _safe_csv_text, list_history


class ExporterTests(unittest.TestCase):
    def test_history_can_page_beyond_first_hundred_and_exports_match_page(self) -> None:
        db = MagicMock()
        totals = MagicMock()
        totals.mappings.return_value.one.return_value = {
            "total": 205,
            "export_count": 31,
            "stored_file_count": 30,
        }
        page = MagicMock()
        ids = [str(uuid4()) for _ in range(10)]
        page.mappings.return_value = [{"id": run_id} for run_id in ids]
        exports = MagicMock()
        exports.mappings.return_value = []
        db.execute.side_effect = [totals, page, exports]
        result = list_history(db, page=11, limit=10)
        self.assertEqual(result["total"], 205)
        self.assertEqual(result["total_pages"], 21)
        self.assertEqual(result["page"], 11)
        self.assertEqual(db.execute.call_args_list[1].args[1], {"limit": 10, "offset": 100})
        self.assertEqual(db.execute.call_args_list[2].args[1]["run_ids"], ids)

    def test_native_mapping_preserves_zero(self) -> None:
        rows = [
            {"estimated_cps": 0.0, "nuclide": "Cs-137"},
            {"estimated_cps": 2.0, "nuclide": "Cs-137"},
            {"estimated_cps": 4.0, "nuclide": "Cs-137"},
        ]
        values, methods, mean = _mapping_values(rows, "native")
        self.assertEqual(values, [0.0, 2.0, 4.0])
        self.assertEqual(methods, ["native_estimate"] * 3)
        self.assertIsNone(mean)

    def test_legacy_mapping_is_explicit_and_does_not_change_positive_values(self) -> None:
        rows = [
            {"estimated_cps": 0.0, "nuclide": "Cs-137"},
            {"estimated_cps": 2.0, "nuclide": "Cs-137"},
            {"estimated_cps": 4.0, "nuclide": "Cs-137"},
        ]
        values, methods, mean = _mapping_values(rows, "nonpositive_to_sector_mean")
        self.assertEqual(values, [3.0, 2.0, 4.0])
        self.assertEqual(mean, {"Cs-137": 3.0})
        self.assertEqual(methods[0], "sector_positive_mean_for_nonpositive")
        self.assertEqual(methods[1:], ["native_estimate", "native_estimate"])

    def test_legacy_mapping_never_mixes_nuclides(self) -> None:
        rows = [
            {"estimated_cps": 0.0, "nuclide": "Am-241"},
            {"estimated_cps": 2.0, "nuclide": "Am-241"},
            {"estimated_cps": 0.0, "nuclide": "Cs-137"},
            {"estimated_cps": 10.0, "nuclide": "Cs-137"},
        ]
        values, _, means = _mapping_values(rows, "nonpositive_to_sector_mean")
        self.assertEqual(values, [2.0, 2.0, 10.0, 10.0])
        self.assertEqual(means, {"Am-241": 2.0, "Cs-137": 10.0})

    def test_csv_text_cannot_become_spreadsheet_formula(self) -> None:
        self.assertEqual(_safe_csv_text("=1+1"), "'=1+1")
        self.assertEqual(_safe_csv_text("spectrum.csv"), "spectrum.csv")

    def test_missing_gis_coordinates_are_interpolated_between_neighbors(self) -> None:
        rows = [
            {"measurement_id": "a", "gis_y": 100.0, "gis_x": 200.0, "acquired_at": None},
            {"measurement_id": "b", "gis_y": None, "gis_x": None, "acquired_at": None},
            {"measurement_id": "c", "gis_y": 120.0, "gis_x": 240.0, "acquired_at": None},
        ]
        repaired, summary = _repair_gis_coordinates(rows)
        self.assertEqual(
            repaired["b"],
            {"gis_y": 110.0, "gis_x": 220.0, "status": "interpolated_missing"},
        )
        self.assertEqual(summary["status_counts"]["interpolated_missing"], 1)

    def test_isolated_coordinate_outlier_is_interpolated(self) -> None:
        rows = [
            {
                "measurement_id": str(index),
                "gis_y": float(index * 10),
                "gis_x": 0.0,
                "acquired_at": None,
            }
            for index in range(7)
        ]
        rows[3]["gis_y"] = 10000.0
        repaired, _ = _repair_gis_coordinates(rows)
        self.assertEqual(repaired["3"]["status"], "interpolated_outlier")
        self.assertAlmostEqual(repaired["3"]["gis_y"], 30.0)

    def test_small_remote_coordinate_cluster_is_interpolated(self) -> None:
        rows = [
            {
                "measurement_id": str(index),
                "gis_y": float(index * 10),
                "gis_x": 0.0,
                "acquired_at": None,
            }
            for index in range(100)
        ]
        rows[50]["gis_y"], rows[50]["gis_x"] = 10000.0, 10000.0
        rows[51]["gis_y"], rows[51]["gis_x"] = 10010.0, 10000.0
        repaired, _ = _repair_gis_coordinates(rows)
        self.assertEqual(repaired["50"]["status"], "interpolated_outlier")
        self.assertEqual(repaired["51"]["status"], "interpolated_outlier")


if __name__ == "__main__":
    unittest.main()
