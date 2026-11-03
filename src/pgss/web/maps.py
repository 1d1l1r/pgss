from __future__ import annotations

import math
from typing import Any

import numpy as np
from fastapi import HTTPException
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import QhullError, cKDTree
from sqlalchemy.orm import Session

from pgss.web.exporter import _analysis_rows, _repair_gis_coordinates


def interpolate_surface(
    points: list[dict[str, Any]], *, size: int = 128, radius_m: float | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    if len(points) < 3:
        return None, "Для поверхности нужны хотя бы три точки с координатами."
    xy = np.array([[point["x"], point["y"]] for point in points], dtype=float)
    origin = xy.min(axis=0)
    local = xy - origin
    unique, inverse = np.unique(local, axis=0, return_inverse=True)
    if len(unique) < 3 or np.linalg.matrix_rank(unique - unique.mean(axis=0)) < 2:
        return None, "Точки лежат на одной линии или совпадают: доступны точки и маршрут."
    weights = np.array([point["live_time_s"] for point in points], dtype=float)
    values = np.array([point["value_cps"] for point in points], dtype=float)
    # Repeated coordinates represent multiple acquisitions, not independent grid vertices.
    rates = np.bincount(inverse, weights=values * weights) / np.bincount(inverse, weights=weights)
    tree = cKDTree(unique)
    nearest_steps = tree.query(unique, k=2)[0][:, 1]
    radius = (
        float(radius_m) if radius_m is not None else max(20.0, float(np.median(nearest_steps)) * 4)
    )
    spans = np.ptp(unique, axis=0)
    nx = max(2, round(size * spans[0] / max(spans)))
    ny = max(2, round(size * spans[1] / max(spans)))
    xs = np.linspace(unique[:, 0].min(), unique[:, 0].max(), nx)
    ys = np.linspace(unique[:, 1].min(), unique[:, 1].max(), ny)
    gx, gy = np.meshgrid(xs, ys)
    try:
        grid = LinearNDInterpolator(unique, rates)(gx, gy)
    except QhullError:
        return (
            None,
            "Не удалось построить поверхность по геометрии точек: доступны точки и маршрут.",
        )
    nearest_distance = tree.query(np.column_stack([gx.ravel(), gy.ravel()]))[0].reshape(grid.shape)
    grid[nearest_distance > radius] = np.nan
    finite = np.isfinite(grid)
    if not finite.any():
        return None, "На выбранной сетке нет ячеек в пределах радиуса: увеличьте сетку или радиус."
    return {
        "x": (xs + origin[0]).tolist(),
        "y": (ys + origin[1]).tolist(),
        "z": [[float(value) if math.isfinite(value) else None for value in row] for row in grid],
        "radius_m": radius,
        "unique_positions": len(unique),
        "method": "linear_delaunay_live_time_weighted_duplicates",
    }, None


def sector_map_payload(
    run: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    layer: str = "total",
    size: int = 128,
    radius_m: float | None = None,
    include_repaired: bool = True,
) -> dict[str, Any]:
    nuclides = sorted({str(row["nuclide"]) for row in rows})
    layers = [{"id": "total", "label": "Общий CPS"}] + [
        {"id": nuclide, "label": f"{nuclide} · net CPS"} for nuclide in nuclides
    ]
    if layer not in {item["id"] for item in layers}:
        raise HTTPException(422, "Для этого запуска нет выбранного слоя карты.")
    if size not in {64, 128, 256}:
        raise HTTPException(422, "Размер сетки: 64, 128 или 256.")
    if radius_m is not None and (not math.isfinite(radius_m) or not 1 <= radius_m <= 10000):
        raise HTTPException(422, "Радиус интерполяции должен быть от 1 до 10000 метров.")
    repaired, coordinate_summary = _repair_gis_coordinates(rows)
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        measurement_id = str(row["measurement_id"])
        item = grouped.setdefault(measurement_id, {"row": row, "results": {}})
        item["results"][str(row["nuclide"])] = row
    points = []
    for measurement_id, item in grouped.items():
        row = item["row"]
        coord = repaired[measurement_id]
        if coord["gis_x"] is None or coord["gis_y"] is None:
            continue
        if not include_repaired and coord["status"] != "original":
            continue
        live = float(row["live_time_s"])
        result = row if layer == "total" else item["results"].get(layer)
        if result is None:
            continue
        value = (
            float(row["total_counts"]) / live
            if layer == "total"
            else float(result["estimated_cps"])
        )
        if not math.isfinite(value):
            continue
        uncertainty = (
            math.sqrt(float(row["total_counts"])) / live
            if layer == "total"
            else result["standard_uncertainty_cps"]
        )
        points.append(
            {
                "measurement_id": measurement_id,
                "analysis_spectrum_id": str(result["analysis_spectrum_id"]),
                "sequence_no": row["sequence_no"],
                "filename": row["original_filename"],
                "acquired_at": row["acquired_at"],
                "x": coord["gis_x"],
                "y": coord["gis_y"],
                "coordinate_status": coord["status"],
                "value_cps": value,
                "uncertainty_cps": float(uncertainty) if uncertainty is not None else None,
                "detected": None if layer == "total" else bool(result["detected"]),
                "live_time_s": live,
            }
        )
    surface, note = interpolate_surface(points, size=size, radius_m=radius_m)
    if not points:
        note = "Нет точек с пригодными координатами и значением выбранного показателя."
    return {
        "run_id": str(run["id"]),
        "site_name": run["site_name"],
        "sector": run["sector"],
        "detector": run["detector"],
        "layer": layer,
        "layers": layers,
        "points": points,
        "surface": surface,
        "note": note,
        "coordinate_system": "EPSG:28413, совместимость с GIS-отчётом; X — восток, Y — север",
        "summary": {
            "total_measurements": len(grouped),
            "mapped_points": len(points),
            "omitted_points": len(grouped) - len(points),
            "repaired_points": sum(point["coordinate_status"] != "original" for point in points),
            "minimum_cps": min((point["value_cps"] for point in points), default=None),
            "maximum_cps": max((point["value_cps"] for point in points), default=None),
            "coordinate_quality": coordinate_summary,
        },
    }


def get_sector_map(db: Session, run_id: str, **options) -> dict[str, Any]:
    run, rows = _analysis_rows(db, run_id)
    return sector_map_payload(run, rows, **options)
