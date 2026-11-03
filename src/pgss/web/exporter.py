from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

MappingMode = Literal["native", "nonpositive_to_sector_mean"]


@dataclass(frozen=True, slots=True)
class ExportArtifact:
    export_run_id: str
    filename: str
    content: bytes
    sha256_hex: str
    result_count: int


@dataclass(frozen=True, slots=True)
class StoredExportArtifact:
    export_run_id: str
    filename: str
    media_type: str
    content: bytes
    sha256_hex: str
    result_count: int


def _analysis_rows(db: Session, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    run = (
        db.execute(
            text(
                "SELECT ar.id, ar.status, ar.algorithm_version, ar.created_at, "
                "sec.name AS sector, site.code AS site_code, site.name AS site_name, "
                "d.code AS detector, b.measurement_date, "
                "ap.name AS profile_name, ap.version AS profile_version "
                "FROM analysis_run ar "
                "JOIN import_batch b ON b.id = ar.batch_id "
                "JOIN sector sec ON sec.id = b.sector_id "
                "JOIN survey_site site ON site.id = sec.site_id "
                "JOIN detector_system d ON d.id = b.detector_id "
                "JOIN analysis_profile ap ON ap.id = ar.profile_id "
                "WHERE ar.id = :run"
            ),
            {"run": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if run is None:
        raise HTTPException(404, "Запуск анализа не найден.")
    if run["status"] != "completed":
        raise HTTPException(409, "Экспортировать можно только завершённый запуск анализа.")

    rows = list(
        db.execute(
            text(
                "SELECT nr.id AS nuclide_result_id, asp.id AS analysis_spectrum_id, m.id AS measurement_id, "
                "m.sequence_no, m.acquired_at, rf.original_filename, rf.relative_path, "
                "m.live_time_s, m.total_counts, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE ST_X(loc.point) END AS longitude, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE ST_Y(loc.point) END AS latitude, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE "
                "ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(ST_X(loc.point), "
                "ST_Y(loc.point)), 4284), 28413)) END AS gis_y, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE "
                "ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(ST_X(loc.point), "
                "ST_Y(loc.point)), 4284), 28413)) END AS gis_x, "
                "loc.elevation_m, loc.source AS coordinate_source, loc.quality_flags, "
                "nr.nuclide, nr.estimated_cps, nr.standard_uncertainty_cps, "
                "nr.decision_threshold_cps, nr.detection_limit_cps, nr.detected, "
                "nr.fit_quality->'qc_flags' AS fit_qc_flags "
                "FROM analysis_spectrum asp "
                "JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
                "JOIN measurement m ON m.id = asp.anchor_measurement_id "
                "JOIN raw_file rf ON rf.id = m.raw_file_id "
                "LEFT JOIN location loc ON loc.id = m.location_id "
                "WHERE asp.analysis_run_id = :run AND asp.window_size = 1 "
                "ORDER BY m.acquired_at NULLS LAST, m.sequence_no NULLS LAST, m.id, nr.nuclide"
            ),
            {"run": run_id},
        ).mappings()
    )
    return dict(run), [dict(row) for row in rows]


def list_analysis_results(
    db: Session,
    run_id: str,
    *,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    run, rows = _analysis_rows(db, run_id)
    total = len(rows)
    coordinate_count = sum(
        row["longitude"] is not None and row["latitude"] is not None for row in rows
    )
    detected_count = sum(bool(row["detected"]) for row in rows)
    qc_count = sum(bool(row["fit_qc_flags"] or row["quality_flags"]) for row in rows)
    page = rows[offset : offset + limit]
    for row in page:
        row["nuclide_result_id"] = str(row["nuclide_result_id"])
        row["fit_qc_flags"] = row["fit_qc_flags"] or []
        row["quality_flags"] = row["quality_flags"] or []
    return {
        "run": run,
        "total": total,
        "limit": limit,
        "offset": offset,
        "summary": {
            "coordinate_count": coordinate_count,
            "detected_count": detected_count,
            "qc_count": qc_count,
        },
        "items": page,
    }


def _safe_csv_text(value: Any) -> str:
    if value is None:
        return ""
    result = str(value)
    if result.startswith(("=", "+", "-", "@")):
        return "'" + result
    return result


def _repair_gis_coordinates(
    rows: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Repair GIS-only coordinates while preserving source WGS84 values."""
    measurements: dict[str, dict[str, Any]] = {}
    for row in rows:
        measurement_id = str(row["measurement_id"])
        measurements.setdefault(
            measurement_id,
            {
                "measurement_id": measurement_id,
                "acquired_at": row.get("acquired_at"),
                "gis_y": row.get("gis_y"),
                "gis_x": row.get("gis_x"),
            },
        )
    ordered = list(measurements.values())

    def valid(point: dict[str, Any]) -> bool:
        try:
            return math.isfinite(float(point["gis_y"])) and math.isfinite(float(point["gis_x"]))
        except (TypeError, ValueError):
            return False

    valid_indexes = [index for index, point in enumerate(ordered) if valid(point)]
    steps = [
        math.hypot(
            float(ordered[right]["gis_y"]) - float(ordered[left]["gis_y"]),
            float(ordered[right]["gis_x"]) - float(ordered[left]["gis_x"]),
        )
        for left, right in zip(valid_indexes, valid_indexes[1:], strict=False)
    ]
    positive_steps = [step for step in steps if step > 0.0 and math.isfinite(step)]
    median_step = statistics.median(positive_steps) if positive_steps else 0.0
    mad_step = (
        statistics.median(abs(step - median_step) for step in positive_steps)
        if positive_steps
        else 0.0
    )
    outlier_threshold_m = max(100.0, median_step * 10.0, median_step + mad_step * 10.0)
    outliers: set[int] = set()
    if len(valid_indexes) >= 6:
        for position, index in enumerate(valid_indexes):
            neighbor_distances: list[float] = []
            if position > 0:
                left = valid_indexes[position - 1]
                neighbor_distances.append(
                    math.hypot(
                        float(ordered[index]["gis_y"]) - float(ordered[left]["gis_y"]),
                        float(ordered[index]["gis_x"]) - float(ordered[left]["gis_x"]),
                    )
                )
            if position + 1 < len(valid_indexes):
                right = valid_indexes[position + 1]
                neighbor_distances.append(
                    math.hypot(
                        float(ordered[index]["gis_y"]) - float(ordered[right]["gis_y"]),
                        float(ordered[index]["gis_x"]) - float(ordered[right]["gis_x"]),
                    )
                )
            if neighbor_distances and min(neighbor_distances) > outlier_threshold_m:
                outliers.add(index)
    if len(valid_indexes) >= 20 and steps:
        segments: list[list[int]] = []
        segment_start = 0
        for edge_index, step in enumerate(steps):
            if step > outlier_threshold_m:
                segments.append(valid_indexes[segment_start : edge_index + 1])
                segment_start = edge_index + 1
        segments.append(valid_indexes[segment_start:])
        largest_segment = max((len(segment) for segment in segments), default=0)
        small_segment_limit = max(3, math.ceil(len(valid_indexes) * 0.01))
        for segment in segments:
            if len(segment) <= small_segment_limit and len(segment) < largest_segment:
                outliers.update(segment)

    anchors = [index for index in valid_indexes if index not in outliers]
    repaired: dict[str, dict[str, Any]] = {}
    for index, point in enumerate(ordered):
        source_status = (
            "outlier" if index in outliers else "missing" if not valid(point) else "original"
        )
        if source_status == "original":
            repaired[point["measurement_id"]] = {
                "gis_y": float(point["gis_y"]),
                "gis_x": float(point["gis_x"]),
                "status": "original",
            }
            continue
        previous = next((anchor for anchor in reversed(anchors) if anchor < index), None)
        following = next((anchor for anchor in anchors if anchor > index), None)
        if previous is not None and following is not None:
            fraction = (index - previous) / (following - previous)
            previous_time = ordered[previous].get("acquired_at")
            following_time = ordered[following].get("acquired_at")
            current_time = point.get("acquired_at")
            if previous_time and current_time and following_time and following_time > previous_time:
                time_fraction = (current_time - previous_time).total_seconds() / (
                    following_time - previous_time
                ).total_seconds()
                if 0.0 <= time_fraction <= 1.0:
                    fraction = time_fraction
            repaired[point["measurement_id"]] = {
                "gis_y": float(ordered[previous]["gis_y"])
                + fraction
                * (float(ordered[following]["gis_y"]) - float(ordered[previous]["gis_y"])),
                "gis_x": float(ordered[previous]["gis_x"])
                + fraction
                * (float(ordered[following]["gis_x"]) - float(ordered[previous]["gis_x"])),
                "status": f"interpolated_{source_status}",
            }
        elif previous is not None or following is not None:
            nearest = previous if previous is not None else following
            repaired[point["measurement_id"]] = {
                "gis_y": float(ordered[nearest]["gis_y"]),
                "gis_x": float(ordered[nearest]["gis_x"]),
                "status": f"nearest_valid_for_{source_status}",
            }
        else:
            repaired[point["measurement_id"]] = {
                "gis_y": None,
                "gis_x": None,
                "status": f"unresolved_{source_status}",
            }

    status_counts: dict[str, int] = {}
    for item in repaired.values():
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
    return repaired, {
        "status_counts": status_counts,
        "median_route_step_m": median_step,
        "outlier_threshold_m": outlier_threshold_m,
    }


def _mapping_values(
    rows: list[dict[str, Any]], mapping_mode: MappingMode
) -> tuple[list[float], list[str], dict[str, float] | None]:
    estimates = [float(row["estimated_cps"]) for row in rows]
    if mapping_mode == "native":
        return estimates, ["native_estimate"] * len(rows), None
    positive_by_nuclide: dict[str, list[float]] = {}
    for row, value in zip(rows, estimates, strict=True):
        if value > 0.0:
            positive_by_nuclide.setdefault(str(row.get("nuclide", "unknown")), []).append(value)
    sector_means = {
        nuclide: sum(values) / len(values) for nuclide, values in positive_by_nuclide.items()
    }
    values = [
        value if value > 0.0 else sector_means.get(str(row.get("nuclide", "unknown")), 0.0)
        for row, value in zip(rows, estimates, strict=True)
    ]
    methods = [
        "native_estimate" if value > 0.0 else "sector_positive_mean_for_nonpositive"
        for value in estimates
    ]
    return values, methods, sector_means


def create_csv_export(
    db: Session,
    *,
    run_id: str,
    actor_user_id: str,
    mapping_mode: MappingMode,
    ip: str | None,
    user_agent: str | None,
) -> ExportArtifact:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise HTTPException(503, "Экспорт требует PostgreSQL/PostGIS.")
    run, rows = _analysis_rows(db, run_id)
    if not rows:
        raise HTTPException(422, "В запуске нет результатов для экспорта.")

    mapping_values, mapping_methods, sector_means = _mapping_values(rows, mapping_mode)
    repaired_coordinates, coordinate_summary = _repair_gis_coordinates(rows)
    profile = "scientific" if mapping_mode == "native" else "gis_legacy"
    parameters = {
        "format": "csv_utf8_bom_semicolon",
        "coordinate_reference_system": "EPSG:4326",
        "mapping_mode": mapping_mode,
        "sector_positive_mean_cps_by_nuclide": sector_means,
        "source_layer": "native_window_1",
        "gis_coordinate_repair": coordinate_summary,
    }

    export_run_id = str(
        db.execute(
            text(
                "INSERT INTO export_run (analysis_run_id, profile, parameters, created_by) "
                "VALUES (:run, :profile, CAST(:parameters AS jsonb), :actor) RETURNING id"
            ),
            {
                "run": run_id,
                "profile": profile,
                "parameters": json.dumps(parameters, ensure_ascii=False),
                "actor": actor_user_id,
            },
        ).scalar_one()
    )

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        [
            "N",
            "filename",
            "acquired_at",
            "longitude_wgs84",
            "latitude_wgs84",
            "gis_y",
            "gis_x",
            "gis_coordinate_status",
            "elevation_m",
            "coordinate_source",
            "nuclide",
            "estimated_cps",
            "standard_uncertainty_cps",
            "decision_threshold_cps",
            "detection_limit_cps",
            "detected",
            "mapping_value_cps",
            "mapping_value_method",
            "qc_flags",
            "analysis_run_id",
            "algorithm_version",
        ]
    )
    for index, (row, mapping_value, mapping_method) in enumerate(
        zip(rows, mapping_values, mapping_methods, strict=True), start=1
    ):
        qc_flags = sorted(set((row["fit_qc_flags"] or []) + (row["quality_flags"] or [])))
        repaired = repaired_coordinates[str(row["measurement_id"])]
        writer.writerow(
            [
                index,
                _safe_csv_text(row["original_filename"]),
                row["acquired_at"].isoformat() if row["acquired_at"] else "",
                row["longitude"] if row["longitude"] is not None else "",
                row["latitude"] if row["latitude"] is not None else "",
                repaired["gis_y"] if repaired["gis_y"] is not None else "",
                repaired["gis_x"] if repaired["gis_x"] is not None else "",
                repaired["status"],
                row["elevation_m"] if row["elevation_m"] is not None else "",
                row["coordinate_source"] or "",
                row["nuclide"],
                row["estimated_cps"],
                row["standard_uncertainty_cps"],
                row["decision_threshold_cps"],
                row["detection_limit_cps"],
                "true" if row["detected"] else "false",
                mapping_value,
                mapping_method,
                "|".join(qc_flags),
                run_id,
                run["algorithm_version"],
            ]
        )
        db.execute(
            text(
                "INSERT INTO export_value "
                "(export_run_id, nuclide_result_id, mapping_value_cps, mapping_value_method) "
                "VALUES (:export, :result, :value, :method)"
            ),
            {
                "export": export_run_id,
                "result": row["nuclide_result_id"],
                "value": mapping_value,
                "method": mapping_method,
            },
        )

    content = b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")
    digest = hashlib.sha256(content).digest()
    safe_sector = re.sub(r"[^A-Za-z0-9_-]+", "_", str(run["sector"])).strip("_") or "sector"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"pgss_{safe_sector}_{timestamp}.csv"
    db.execute(
        text(
            "UPDATE export_run SET output_sha256 = :sha, output_filename = :filename, "
            "output_media_type = :media, output_content = :content WHERE id = :id"
        ),
        {
            "sha": digest,
            "filename": filename,
            "media": "text/csv; charset=utf-8",
            "content": content,
            "id": export_run_id,
        },
    )
    db.execute(
        text(
            "INSERT INTO audit_event "
            "(actor_user_id, action, entity_type, entity_id, after_data, algorithm_version, ip, user_agent) "
            "VALUES (:actor, 'export.created', 'export_run', :entity, CAST(:after AS jsonb), "
            ":algorithm, :ip, :agent)"
        ),
        {
            "actor": actor_user_id,
            "entity": export_run_id,
            "after": json.dumps(
                {
                    "analysis_run_id": run_id,
                    "profile": profile,
                    "parameters": parameters,
                    "result_count": len(rows),
                    "sha256": digest.hex(),
                },
                ensure_ascii=False,
            ),
            "algorithm": run["algorithm_version"],
            "ip": ip,
            "agent": user_agent,
        },
    )
    db.commit()

    return ExportArtifact(
        export_run_id=export_run_id,
        filename=filename,
        content=content,
        sha256_hex=digest.hex(),
        result_count=len(rows),
    )


def create_xlsx_export(
    db: Session,
    *,
    run_id: str,
    actor_user_id: str,
    mapping_mode: MappingMode,
    ip: str | None,
    user_agent: str | None,
) -> ExportArtifact:
    try:
        import xlsxwriter
    except ImportError as exc:  # pragma: no cover - deployment configuration guard
        raise HTTPException(503, "Модуль Excel-экспорта не установлен на сервере.") from exc

    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise HTTPException(503, "Экспорт требует PostgreSQL/PostGIS.")
    run, rows = _analysis_rows(db, run_id)
    if not rows:
        raise HTTPException(422, "В запуске нет результатов для экспорта.")

    mapping_values, mapping_methods, sector_means = _mapping_values(rows, mapping_mode)
    repaired_coordinates, coordinate_summary = _repair_gis_coordinates(rows)
    profile = "scientific" if mapping_mode == "native" else "gis_legacy"
    parameters = {
        "format": "xlsx",
        "gis_coordinate_reference_system": "EPSG:28413",
        "gis_projection_compatibility": "source_lon_lat_assigned_epsg_4284_without_datum_shift",
        "detail_coordinate_reference_system": "EPSG:4326",
        "mapping_mode": mapping_mode,
        "sector_positive_mean_cps_by_nuclide": sector_means,
        "source_layer": "native_window_1",
        "gis_coordinate_repair": coordinate_summary,
    }
    export_run_id = str(
        db.execute(
            text(
                "INSERT INTO export_run (analysis_run_id, profile, parameters, created_by) "
                "VALUES (:run, :profile, CAST(:parameters AS jsonb), :actor) RETURNING id"
            ),
            {
                "run": run_id,
                "profile": profile,
                "parameters": json.dumps(parameters, ensure_ascii=False),
                "actor": actor_user_id,
            },
        ).scalar_one()
    )

    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(
        buffer,
        {
            "in_memory": True,
            "constant_memory": False,
            "remove_timezone": True,
        },
    )
    workbook.set_properties(
        {
            "title": f"PGSS: {run['site_name']} / {run['sector']}",
            "subject": "Результаты анализа гамма-спектров",
            "author": "PGSS",
            "comments": f"Запуск анализа {run_id}",
        }
    )
    gis_sheet = workbook.add_worksheet("ГИС")
    passport_sheet = workbook.add_worksheet("Паспорт")
    results_sheet = workbook.add_worksheet("Данные")
    gis_sheet.hide_gridlines(2)
    results_sheet.hide_gridlines(2)
    passport_sheet.hide_gridlines(2)

    header_format = workbook.add_format(
        {
            "bold": True,
            "font_color": "#FFFFFF",
            "bg_color": "#176E53",
            "border": 1,
            "border_color": "#DCE4DF",
            "align": "center",
            "valign": "vcenter",
            "text_wrap": True,
        }
    )
    text_format = workbook.add_format({"valign": "vcenter"})
    integer_format = workbook.add_format({"num_format": "0", "valign": "vcenter"})
    cps_format = workbook.add_format({"num_format": "0.000", "valign": "vcenter"})
    coordinate_format = workbook.add_format({"num_format": "0.000000", "valign": "vcenter"})
    date_format = workbook.add_format({"num_format": "dd.mm.yyyy hh:mm:ss", "valign": "vcenter"})
    passport_title = workbook.add_format({"bold": True, "font_size": 14, "font_color": "#17231F"})
    passport_label = workbook.add_format(
        {"bold": True, "font_color": "#FFFFFF", "bg_color": "#176E53"}
    )
    passport_value = workbook.add_format({"text_wrap": True, "valign": "top"})

    available_nuclides = set(str(row["nuclide"]) for row in rows)
    preferred_nuclides = ["Am-241", "Cs-137", "Eu-152"]
    selected_nuclides = [nuclide for nuclide in preferred_nuclides if nuclide in available_nuclides]
    selected_nuclides.extend(sorted(available_nuclides - set(selected_nuclides)))
    gis_nuclide_labels = {
        "Am-241": "Am_60",
        "Cs-137": "Cs_662",
        "Eu-152": "Eu_152_344",
    }
    gis_headers = ["N", "Имя файла", "Дата/время", "Y", "X", "CPS"]
    gis_headers.extend(
        f"CPS_{gis_nuclide_labels.get(nuclide, re.sub(r'[^A-Za-z0-9]+', '_', nuclide).strip('_'))}"
        for nuclide in selected_nuclides
    )
    for column, header in enumerate(gis_headers):
        gis_sheet.write(0, column, header, header_format)

    mapping_by_result_id = {
        str(row["nuclide_result_id"]): (mapping_value, mapping_method)
        for row, mapping_value, mapping_method in zip(
            rows, mapping_values, mapping_methods, strict=True
        )
    }
    measurements: dict[str, dict[str, Any]] = {}
    for row in rows:
        measurement_id = str(row["measurement_id"])
        measurement = measurements.setdefault(
            measurement_id,
            {
                "measurement_id": measurement_id,
                "original_filename": row["original_filename"],
                "acquired_at": row["acquired_at"],
                "live_time_s": row["live_time_s"],
                "total_counts": row["total_counts"],
                "nuclides": {},
            },
        )
        mapping_value, mapping_method = mapping_by_result_id[str(row["nuclide_result_id"])]
        measurement["nuclides"][str(row["nuclide"])] = {
            "mapping_value": mapping_value,
            "mapping_method": mapping_method,
        }

    for index, measurement in enumerate(measurements.values(), start=1):
        excel_row = index
        acquired_at = measurement["acquired_at"]
        if acquired_at is not None and acquired_at.tzinfo is not None:
            acquired_at = acquired_at.astimezone(UTC).replace(tzinfo=None)
        gis_sheet.write_number(excel_row, 0, index, integer_format)
        gis_sheet.write_string(excel_row, 1, str(measurement["original_filename"]), text_format)
        if acquired_at is None:
            gis_sheet.write_blank(excel_row, 2, None, date_format)
        else:
            gis_sheet.write_datetime(excel_row, 2, acquired_at, date_format)
        repaired = repaired_coordinates[measurement["measurement_id"]]
        for column, value in ((3, repaired["gis_y"]), (4, repaired["gis_x"])):
            if value is None:
                gis_sheet.write_blank(excel_row, column, None, coordinate_format)
            else:
                gis_sheet.write_number(excel_row, column, float(value), coordinate_format)
        live_time = float(measurement["live_time_s"] or 0.0)
        if live_time > 0.0 and measurement["total_counts"] is not None:
            gis_sheet.write_number(
                excel_row, 5, float(measurement["total_counts"]) / live_time, cps_format
            )
        else:
            gis_sheet.write_blank(excel_row, 5, None, cps_format)
        for offset, nuclide in enumerate(selected_nuclides, start=6):
            result = measurement["nuclides"].get(nuclide)
            if result is None:
                gis_sheet.write_blank(excel_row, offset, None, cps_format)
                continue
            gis_sheet.write_number(excel_row, offset, float(result["mapping_value"]), cps_format)

    gis_sheet.add_table(
        0,
        0,
        len(measurements),
        len(gis_headers) - 1,
        {
            "name": "GisResults",
            "style": "Table Style Medium 4",
            "columns": [{"header": header} for header in gis_headers],
        },
    )
    gis_sheet.freeze_panes(1, 2)
    gis_sheet.set_row(0, 34)
    gis_sheet.set_column(0, 0, 7)
    gis_sheet.set_column(1, 1, 54)
    gis_sheet.set_column(2, 2, 21)
    gis_sheet.set_column(3, 4, 15)
    gis_sheet.set_column(5, len(gis_headers) - 1, 18)

    headers = [
        "N",
        "Имя файла",
        "Дата и время (UTC)",
        "Долгота WGS84",
        "Широта WGS84",
        "Высота, м",
        "Источник координат",
        "Нуклид",
        "CPS",
        "u(CPS)",
        "Порог решения, CPS",
        "MDA, CPS",
        "Обнаружено",
        "Значение для карты, CPS",
        "Метод картографирования",
        "Флаги QC",
        "ID запуска анализа",
        "Версия алгоритма",
        "Y для ГИС",
        "X для ГИС",
        "Статус координат ГИС",
    ]
    for column, header in enumerate(headers):
        results_sheet.write(0, column, header, header_format)

    for index, (row, mapping_value, mapping_method) in enumerate(
        zip(rows, mapping_values, mapping_methods, strict=True), start=1
    ):
        qc_flags = sorted(set((row["fit_qc_flags"] or []) + (row["quality_flags"] or [])))
        repaired = repaired_coordinates[str(row["measurement_id"])]
        excel_row = index
        acquired_at = row["acquired_at"]
        if acquired_at is not None and acquired_at.tzinfo is not None:
            acquired_at = acquired_at.astimezone(UTC).replace(tzinfo=None)
        results_sheet.write_number(excel_row, 0, index, integer_format)
        results_sheet.write_string(excel_row, 1, str(row["original_filename"]), text_format)
        if acquired_at is None:
            results_sheet.write_blank(excel_row, 2, None, date_format)
        else:
            results_sheet.write_datetime(excel_row, 2, acquired_at, date_format)
        for column, value in ((3, row["longitude"]), (4, row["latitude"])):
            if value is None:
                results_sheet.write_blank(excel_row, column, None, coordinate_format)
            else:
                results_sheet.write_number(excel_row, column, float(value), coordinate_format)
        if row["elevation_m"] is None:
            results_sheet.write_blank(excel_row, 5, None, cps_format)
        else:
            results_sheet.write_number(excel_row, 5, float(row["elevation_m"]), cps_format)
        results_sheet.write_string(excel_row, 6, str(row["coordinate_source"] or ""), text_format)
        results_sheet.write_string(excel_row, 7, str(row["nuclide"]), text_format)
        for column, value in (
            (8, row["estimated_cps"]),
            (9, row["standard_uncertainty_cps"]),
            (10, row["decision_threshold_cps"]),
            (11, row["detection_limit_cps"]),
            (13, mapping_value),
        ):
            results_sheet.write_number(excel_row, column, float(value), cps_format)
        results_sheet.write_string(excel_row, 12, "да" if row["detected"] else "нет", text_format)
        results_sheet.write_string(excel_row, 14, mapping_method, text_format)
        if qc_flags:
            results_sheet.write_string(excel_row, 15, " | ".join(qc_flags), text_format)
        else:
            results_sheet.write_blank(excel_row, 15, None, text_format)
        results_sheet.write_string(excel_row, 16, run_id, text_format)
        results_sheet.write_string(excel_row, 17, str(run["algorithm_version"]), text_format)
        for column, value in ((18, repaired["gis_y"]), (19, repaired["gis_x"])):
            if value is None:
                results_sheet.write_blank(excel_row, column, None, coordinate_format)
            else:
                results_sheet.write_number(excel_row, column, float(value), coordinate_format)
        results_sheet.write_string(excel_row, 20, repaired["status"], text_format)
        db.execute(
            text(
                "INSERT INTO export_value "
                "(export_run_id, nuclide_result_id, mapping_value_cps, mapping_value_method) "
                "VALUES (:export, :result, :value, :method)"
            ),
            {
                "export": export_run_id,
                "result": row["nuclide_result_id"],
                "value": mapping_value,
                "method": mapping_method,
            },
        )

    results_sheet.add_table(
        0,
        0,
        len(rows),
        len(headers) - 1,
        {
            "name": "AnalysisResults",
            "style": "Table Style Medium 4",
            "columns": [{"header": header} for header in headers],
        },
    )
    results_sheet.freeze_panes(1, 2)
    results_sheet.set_row(0, 34)
    results_sheet.set_column(0, 0, 7)
    results_sheet.set_column(1, 1, 54)
    results_sheet.set_column(2, 2, 21)
    results_sheet.set_column(3, 5, 17)
    results_sheet.set_column(6, 7, 20)
    results_sheet.set_column(8, 13, 19)
    results_sheet.set_column(14, 15, 38)
    results_sheet.set_column(16, 16, 38)
    results_sheet.set_column(17, 17, 27)
    results_sheet.set_column(18, 19, 17)
    results_sheet.set_column(20, 20, 30)
    results_sheet.conditional_format(
        1,
        12,
        len(rows),
        12,
        {
            "type": "text",
            "criteria": "containing",
            "value": "да",
            "format": workbook.add_format(
                {"bg_color": "#E3F3EC", "font_color": "#176E53", "bold": True}
            ),
        },
    )
    results_sheet.conditional_format(
        1,
        15,
        len(rows),
        15,
        {
            "type": "no_blanks",
            "format": workbook.add_format({"bg_color": "#FFF4D6", "font_color": "#7D5410"}),
        },
    )

    passport_sheet.write("A1", "Паспорт выгрузки PGSS", passport_title)
    passport_rows = [
        ("Объект", f"{run['site_code']} — {run['site_name']}"),
        ("Сектор", str(run["sector"])),
        ("Детектор", str(run["detector"])),
        ("ID запуска анализа", run_id),
        ("ID выгрузки", export_run_id),
        ("Версия алгоритма", str(run["algorithm_version"])),
        ("Количество результатов", len(rows)),
        ("Количество точек ГИС", len(measurements)),
        (
            "Восстановление координат ГИС",
            json.dumps(coordinate_summary["status_counts"], ensure_ascii=False, sort_keys=True),
        ),
        (
            "Порог изолированного выброса",
            f"{coordinate_summary['outlier_threshold_m']:.1f} м; медианный шаг маршрута "
            f"{coordinate_summary['median_route_step_m']:.1f} м",
        ),
        (
            "Координаты вкладки ГИС",
            "EPSG:28413 — Pulkovo 1942 / Gauss-Kruger zone 13. Для совместимости "
            "со старым отчётом исходные lon/lat назначаются как EPSG:4284 без datum-сдвига.",
        ),
        ("Исходные координаты вкладки Данные", "EPSG:4326 (WGS84)"),
        ("Режим значения для карты", mapping_mode),
        (
            "Среднее положительных CPS сектора",
            json.dumps(sector_means, ensure_ascii=False, sort_keys=True)
            if sector_means is not None
            else "не применяется",
        ),
        (
            "Примечание",
            "Вкладка «ГИС» содержит одну строку на точку, общий CPS и по одному столбцу "
            "CPS для каждого нуклида, выбранного в этом запуске анализа. "
            "Пустые и явно изолированные координаты восстанавливаются по соседним "
            "достоверным точкам только для ГИС-выгрузки; исходные WGS84 не меняются. "
            "Вкладка «Данные» содержит полные научные результаты. CPS анализа хранится "
            "отдельно и может отличаться от значения для карты только в явно выбранном "
            "legacy-режиме.",
        ),
    ]
    for row_index, (label, value) in enumerate(passport_rows, start=2):
        passport_sheet.write(row_index, 0, label, passport_label)
        if isinstance(value, (int, float)):
            passport_sheet.write_number(row_index, 1, value)
        else:
            passport_sheet.write_string(row_index, 1, str(value), passport_value)
    passport_sheet.set_column("A:A", 38)
    passport_sheet.set_column("B:B", 78)
    passport_sheet.set_row(len(passport_rows) + 1, 84)
    workbook.close()

    content = buffer.getvalue()
    digest = hashlib.sha256(content).digest()
    safe_sector = re.sub(r"[^A-Za-z0-9_-]+", "_", str(run["sector"])).strip("_") or "sector"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"pgss_{safe_sector}_{timestamp}.xlsx"
    db.execute(
        text(
            "UPDATE export_run SET output_sha256 = :sha, output_filename = :filename, "
            "output_media_type = :media, output_content = :content WHERE id = :id"
        ),
        {
            "sha": digest,
            "filename": filename,
            "media": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "content": content,
            "id": export_run_id,
        },
    )
    db.execute(
        text(
            "INSERT INTO audit_event "
            "(actor_user_id, action, entity_type, entity_id, after_data, algorithm_version, ip, user_agent) "
            "VALUES (:actor, 'export.created', 'export_run', :entity, CAST(:after AS jsonb), "
            ":algorithm, :ip, :agent)"
        ),
        {
            "actor": actor_user_id,
            "entity": export_run_id,
            "after": json.dumps(
                {
                    "analysis_run_id": run_id,
                    "profile": profile,
                    "parameters": parameters,
                    "result_count": len(rows),
                    "sha256": digest.hex(),
                },
                ensure_ascii=False,
            ),
            "algorithm": run["algorithm_version"],
            "ip": ip,
            "agent": user_agent,
        },
    )
    db.commit()

    return ExportArtifact(
        export_run_id=export_run_id,
        filename=filename,
        content=content,
        sha256_hex=digest.hex(),
        result_count=len(rows),
    )


def list_history(db: Session, *, limit: int = 10, page: int = 1) -> dict[str, Any]:
    limit = min(max(limit, 1), 100)
    totals = (
        db.execute(
            text(
                "SELECT (SELECT count(*) FROM analysis_run) AS total, "
                "(SELECT count(*) FROM export_run) AS export_count, "
                "(SELECT count(*) FROM export_run WHERE output_content IS NOT NULL) AS stored_file_count"
            )
        )
        .mappings()
        .one()
    )
    total = int(totals["total"])
    total_pages = max(1, math.ceil(total / limit))
    page = min(max(page, 1), total_pages)
    offset = (page - 1) * limit
    runs = [
        dict(row)
        for row in db.execute(
            text(
                "WITH page_runs AS (SELECT * FROM analysis_run "
                "ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset) "
                "SELECT ar.id, ar.status, ar.algorithm_version, ar.created_at, ar.completed_at, "
                "u.email AS created_by, site.code AS site_code, site.name AS site_name, "
                "sec.name AS sector, d.code AS detector, ap.name AS profile_name, "
                "ap.version AS profile_version, "
                "COUNT(nr.id) FILTER (WHERE asp.window_size = 1)::int AS result_count, "
                "COUNT(nr.id) FILTER (WHERE asp.window_size = 1 AND nr.detected)::int "
                "AS detected_count, "
                "AVG(nr.estimated_cps) FILTER (WHERE asp.window_size = 1) AS mean_cps "
                "FROM page_runs ar "
                "JOIN import_batch b ON b.id = ar.batch_id "
                "JOIN sector sec ON sec.id = b.sector_id "
                "JOIN survey_site site ON site.id = sec.site_id "
                "JOIN detector_system d ON d.id = b.detector_id "
                "JOIN analysis_profile ap ON ap.id = ar.profile_id "
                "JOIN app_user u ON u.id = ar.created_by "
                "LEFT JOIN analysis_spectrum asp ON asp.analysis_run_id = ar.id "
                "LEFT JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
                "GROUP BY ar.id, ar.status, ar.algorithm_version, ar.created_at, ar.completed_at, "
                "u.email, site.code, site.name, sec.name, d.code, "
                "ap.name, ap.version "
                "ORDER BY ar.created_at DESC, ar.id DESC"
            ),
            {"limit": limit, "offset": offset},
        ).mappings()
    ]
    exports = [
        dict(row)
        for row in db.execute(
            text(
                "SELECT er.id, er.analysis_run_id, er.profile, er.parameters, er.created_at, "
                "u.email AS created_by, encode(er.output_sha256, 'hex') AS sha256, "
                "er.output_filename, er.output_media_type, "
                "octet_length(er.output_content) AS output_bytes, "
                "COUNT(ev.nuclide_result_id)::int AS result_count "
                "FROM export_run er "
                "JOIN app_user u ON u.id = er.created_by "
                "LEFT JOIN export_value ev ON ev.export_run_id = er.id "
                "WHERE er.analysis_run_id IN :run_ids "
                "GROUP BY er.id, u.email "
                "ORDER BY er.created_at DESC"
            ).bindparams(bindparam("run_ids", expanding=True)),
            {"run_ids": [row["id"] for row in runs]},
        ).mappings()
    ]
    run_by_id: dict[str, dict[str, Any]] = {}
    for run in runs:
        run["id"] = str(run["id"])
        run["exports"] = []
        run_by_id[run["id"]] = run
    for export in exports:
        export["id"] = str(export["id"])
        analysis_run_id = str(export.pop("analysis_run_id"))
        export["available"] = export["output_bytes"] is not None
        if analysis_run_id in run_by_id:
            run_by_id[analysis_run_id]["exports"].append(export)
    return {
        "runs": runs,
        "run_count": len(runs),
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "export_count": int(totals["export_count"]),
        "stored_file_count": int(totals["stored_file_count"]),
    }


def load_stored_export(db: Session, export_id: str) -> StoredExportArtifact:
    row = (
        db.execute(
            text(
                "SELECT er.id, er.output_filename, er.output_media_type, er.output_content, "
                "encode(er.output_sha256, 'hex') AS sha256, "
                "COUNT(ev.nuclide_result_id)::int AS result_count "
                "FROM export_run er "
                "LEFT JOIN export_value ev ON ev.export_run_id = er.id "
                "WHERE er.id = :id GROUP BY er.id"
            ),
            {"id": export_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Выгрузка не найдена.")
    if row["output_content"] is None:
        raise HTTPException(
            409,
            "Эта старая запись не содержит сохранённого файла. Создайте выгрузку повторно.",
        )
    return StoredExportArtifact(
        export_run_id=str(row["id"]),
        filename=row["output_filename"] or f"pgss_export_{row['id']}",
        media_type=row["output_media_type"] or "application/octet-stream",
        content=bytes(row["output_content"]),
        sha256_hex=row["sha256"],
        result_count=row["result_count"],
    )
