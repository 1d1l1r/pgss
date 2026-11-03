from __future__ import annotations

import unittest

from fastapi import HTTPException

from pgss.web.maps import interpolate_surface, sector_map_payload


def point(x, y, value, live=10):
    return {"x": x, "y": y, "value_cps": value, "live_time_s": live}


class SectorMapTests(unittest.TestCase):
    def test_linear_surface_preserves_plane_in_projected_coordinates(self):
        points = [
            point(13695000 + x, 5537000 + y, x + y) for x, y in [(0, 0), (10, 0), (0, 10), (10, 10)]
        ]
        grid, note = interpolate_surface(points, size=5)
        self.assertIsNone(note)
        self.assertAlmostEqual(grid["z"][2][2], 10)
        self.assertEqual(grid["x"][0], 13695000)
        self.assertEqual(grid["y"][0], 5537000)

    def test_coincident_positions_are_live_time_weighted(self):
        grid, _ = interpolate_surface(
            [
                point(0, 0, 4, 10),
                point(0, 0, 12, 30),
                point(10, 0, 5),
                point(0, 10, 6),
            ],
            size=5,
        )
        self.assertAlmostEqual(grid["z"][0][0], 10)
        self.assertEqual(grid["unique_positions"], 3)
        self.assertIsNone(grid["z"][-1][-1], "outside convex hull must stay empty")

    def test_sparse_unsampled_center_is_masked_by_radius(self):
        grid, _ = interpolate_surface(
            [point(0, 0, 1), point(100, 0, 2), point(0, 100, 3)], size=21, radius_m=5
        )
        self.assertIsNone(grid["z"][5][5])

    def test_collinear_points_still_allow_point_map(self):
        grid, note = interpolate_surface([point(0, 0, 1), point(1, 0, 2), point(2, 0, 3)])
        self.assertIsNone(grid)
        self.assertIn("одной линии", note)

    def test_total_rate_is_not_sum_of_nuclides_and_negative_net_cps_survives(self):
        base = {
            "measurement_id": "m1",
            "analysis_spectrum_id": "s1",
            "sequence_no": 1,
            "acquired_at": None,
            "gis_x": 100,
            "gis_y": 200,
            "live_time_s": 10,
            "total_counts": 1000,
            "original_filename": "spectrum.csv",
            "detected": False,
            "standard_uncertainty_cps": 1,
        }
        rows = [
            {**base, "nuclide": "Cs-137", "estimated_cps": -2},
            {**base, "nuclide": "Am-241", "estimated_cps": 3},
        ]
        run = {"id": "run", "site_name": "site", "sector": "sector", "detector": "detector"}
        gross = sector_map_payload(run, rows)
        self.assertEqual(len(gross["points"]), 1)
        self.assertEqual(gross["points"][0]["value_cps"], 100)
        self.assertEqual(len(gross["layers"]), 3)
        net = sector_map_payload(run, rows, layer="Cs-137")
        self.assertEqual(net["points"][0]["value_cps"], -2)
        with self.assertRaises(HTTPException):
            sector_map_payload(run, rows, layer="Eu-152")

    def test_missing_coordinates_are_marked_and_can_be_excluded(self):
        run = {"id": "run", "site_name": "site", "sector": "sector", "detector": "detector"}
        rows = [
            {
                "measurement_id": str(i),
                "analysis_spectrum_id": str(i),
                "sequence_no": i,
                "acquired_at": None,
                "gis_x": x,
                "gis_y": y,
                "live_time_s": 10,
                "total_counts": 100,
                "original_filename": f"{i}.csv",
                "detected": True,
                "standard_uncertainty_cps": 1,
                "nuclide": "Cs-137",
                "estimated_cps": 2,
            }
            for i, (x, y) in enumerate([(0, 0), (None, None), (10, 10), (0, 10)])
        ]
        restored = sector_map_payload(run, rows)
        self.assertEqual(restored["summary"]["repaired_points"], 1)
        self.assertEqual(restored["points"][1]["coordinate_status"], "interpolated_missing")
        original = sector_map_payload(run, rows, include_repaired=False)
        self.assertEqual(len(original["points"]), 3)
        self.assertEqual(original["summary"]["omitted_points"], 1)


if __name__ == "__main__":
    unittest.main()
