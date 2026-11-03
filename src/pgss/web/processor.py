from __future__ import annotations

import json
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from math import sqrt
from typing import Any

import numpy as np
from fastapi import HTTPException
from scipy.special import ndtr
from sqlalchemy import text
from sqlalchemy.orm import Session

from pgss.analysis import (
    CS137_ENERGY_KEV,
    NativeSpectrumInput,
    WindowInput,
    centered_rolling_spectra,
    estimate_peak_roi_cps,
    fit_cs137_calibration,
    fit_cs137_poisson_window,
    fit_intrinsic_lanthanum_calibration,
    rebin_counts_to_energy,
)
from pgss.domain import CalibrationCoefficients

ALGORITHM_VERSION = "pgss-cps-poisson-0.5.0"
CALIBRATION_VERSION = "cs137-or-la-piecewise-affine-0.3.0"
RESOLUTION_MODEL_VERSION = "batch-cal-fwhm-or-factory-prior-0.2.0"
PROFILE_NAME = "Полевой CPS — Cs-137, Poisson"
PROFILE_VERSION = 5
ENERGY_EDGES_KEV = np.arange(0.0, 901.0, 1.0)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


@dataclass(frozen=True, slots=True)
class CalibrationPoint:
    event_id: str
    batch_id: str
    sector: str
    source_folder: str
    source_kind: str
    acquired_at: datetime | None
    zero_kev: float
    slope_kev_per_channel: float
    fit: dict[str, Any]


@dataclass(frozen=True, slots=True)
class NeighborEstimate:
    estimated_cps: float
    standard_uncertainty_cps: float
    decision_threshold_cps: float
    detection_limit_cps: float
    detected: bool


def _fit_calibrations(
    db: Session,
    *,
    batch_id: str,
) -> tuple[list[CalibrationPoint], str]:
    rows = list(
        db.execute(
            text(
                "SELECT ce.id, ce.batch_id, ce.acquired_at, ce.counts, rb.sha256, "
                "b.source_folder_name, sec.name AS sector "
                "FROM calibration_event ce JOIN import_batch b ON b.id = ce.batch_id "
                "JOIN sector sec ON sec.id = b.sector_id "
                "JOIN raw_file rf ON rf.id = ce.raw_file_id "
                "JOIN raw_blob rb ON rb.id = rf.blob_id "
                "WHERE ce.batch_id = :batch ORDER BY ce.acquired_at NULLS LAST, ce.id"
            ),
            {"batch": batch_id},
        ).mappings()
    )
    points: list[CalibrationPoint] = []
    seen_hashes: set[bytes] = set()
    for row in rows:
        digest = bytes(row["sha256"])
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        try:
            fit = fit_cs137_calibration(row["counts"])
        except (ValueError, ArithmeticError) as exc:
            db.execute(
                text(
                    "UPDATE calibration_event SET fit_result = CAST(:fit AS jsonb), "
                    "qc_status = 'error' WHERE id = :id"
                ),
                {"id": row["id"], "fit": _json({"error": str(exc)})},
            )
            continue
        fit_data = asdict(fit)
        quality = "warning" if fit.reduced_deviance > 5.0 else "accepted"
        db.execute(
            text(
                "UPDATE calibration_event SET fit_result = CAST(:fit AS jsonb), "
                "qc_status = :quality WHERE id = :id"
            ),
            {"id": row["id"], "fit": _json(fit_data), "quality": quality},
        )
        points.append(
            CalibrationPoint(
                event_id=str(row["id"]),
                batch_id=str(row["batch_id"]),
                sector=str(row["sector"]),
                source_folder=str(row["source_folder_name"]),
                source_kind="cs137_cal",
                acquired_at=row["acquired_at"],
                zero_kev=0.0,
                slope_kev_per_channel=fit.slope_kev_per_channel_zero_fixed,
                fit=fit_data,
            )
        )
    return points, "current_batch_cal" if points else "none"


def _fit_lanthanum_blocks(
    measurements: list[Any],
    *,
    batch_id: str,
    sector: str,
    source_folder: str,
    block_size: int = 30,
) -> list[CalibrationPoint]:
    grouped: dict[str, list[Any]] = {}
    for row in measurements:
        grouped.setdefault(str(row["run_id"]), []).append(row)
    points: list[CalibrationPoint] = []
    for rows in grouped.values():
        chunks = [rows[index : index + block_size] for index in range(0, len(rows), block_size)]
        if len(chunks) > 1 and len(chunks[-1]) < 10:
            chunks[-2].extend(chunks.pop())
        for chunk in chunks:
            if len(chunk) < 10:
                continue
            try:
                fit = fit_intrinsic_lanthanum_calibration(
                    np.sum([row["counts"] for row in chunk], axis=0)
                )
            except (ValueError, ArithmeticError):
                continue
            times = [row["acquired_at"] for row in chunk if row["acquired_at"] is not None]
            acquired_at = sorted(times)[len(times) // 2] if times else None
            points.append(
                CalibrationPoint(
                    event_id=f"la:{chunk[len(chunk) // 2]['id']}",
                    batch_id=batch_id,
                    sector=sector,
                    source_folder=source_folder,
                    source_kind="la138_internal",
                    acquired_at=acquired_at,
                    zero_kev=fit.zero_kev,
                    slope_kev_per_channel=fit.slope_kev_per_channel,
                    fit={
                        "low_reference_kev": fit.low_reference_kev,
                        "high_reference_kev": fit.high_reference_kev,
                        "low_peak": asdict(fit.low_peak),
                        "high_peak": asdict(fit.high_peak),
                        "block_measurement_ids": [str(row["id"]) for row in chunk],
                    },
                )
            )
    return points


def _point_reduced_deviance(point: CalibrationPoint) -> float:
    if point.source_kind == "cs137_cal":
        return float(point.fit["reduced_deviance"])
    return float(point.fit["high_peak"]["reduced_deviance"])


def _point_payload(point: CalibrationPoint, target_batch_id: str) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "calibration_reference_id": point.event_id,
        "batch_id": point.batch_id,
        "sector": point.sector,
        "source_folder": point.source_folder,
        "source_kind": point.source_kind,
        "is_target_batch": point.batch_id == target_batch_id,
        "acquired_at": point.acquired_at,
        "zero_kev": point.zero_kev,
        "slope_kev_per_channel": point.slope_kev_per_channel,
        "reduced_deviance": _point_reduced_deviance(point),
    }
    if point.source_kind == "cs137_cal":
        payload.update(
            centroid_channel=point.fit["centroid_channel"],
            centroid_std_channel=point.fit["centroid_std_channel"],
            fwhm_channel=point.fit["fwhm_channel"],
            fwhm_kev=point.fit["fwhm_channel"] * point.slope_kev_per_channel,
            resolution_percent_662kev=(
                point.fit["fwhm_channel"] * point.slope_kev_per_channel / CS137_ENERGY_KEV * 100.0
            ),
        )
    else:
        payload.update(
            low_centroid_channel=point.fit["low_peak"]["centroid_channel"],
            high_centroid_channel=point.fit["high_peak"]["centroid_channel"],
            low_reduced_deviance=point.fit["low_peak"]["reduced_deviance"],
            high_reduced_deviance=point.fit["high_peak"]["reduced_deviance"],
            support_count=len(point.fit["block_measurement_ids"]),
        )
    return payload


def _derive_cs137_fwhm(
    points: list[CalibrationPoint], factory_resolution_percent: float
) -> tuple[float, dict[str, Any]]:
    values = np.asarray(
        [
            point.fit["fwhm_channel"] * point.slope_kev_per_channel
            for point in points
            if point.source_kind == "cs137_cal" and point.fit.get("fwhm_channel") is not None
        ],
        dtype=float,
    )
    values = values[np.isfinite(values) & (values >= 3.0) & (values <= 60.0)]
    if values.size:
        median = float(np.median(values))
        mad = float(np.median(np.abs(values - median)))
        tolerance = max(1.0, 4.5 * mad)
        accepted = values[np.abs(values - median) <= tolerance]
        fwhm = float(np.median(accepted))
        return fwhm, {
            "source": "current_batch_cs137_cal",
            "fwhm_kev_662": fwhm,
            "resolution_percent_662kev": fwhm / CS137_ENERGY_KEV * 100.0,
            "accepted_point_count": int(accepted.size),
            "raw_point_count": int(values.size),
            "fwhm_kev_mad": mad,
            "fwhm_kev_min": float(np.min(accepted)),
            "fwhm_kev_max": float(np.max(accepted)),
        }
    fwhm = CS137_ENERGY_KEV * factory_resolution_percent / 100.0
    return fwhm, {
        "source": "factory_resolution_prior",
        "fwhm_kev_662": fwhm,
        "resolution_percent_662kev": factory_resolution_percent,
        "accepted_point_count": 0,
        "raw_point_count": 0,
        "fwhm_kev_mad": None,
        "fwhm_kev_min": None,
        "fwhm_kev_max": None,
    }


def _calibration_at(
    points: list[CalibrationPoint], acquired_at: datetime | None
) -> tuple[CalibrationCoefficients, str]:
    timed = sorted(
        (point for point in points if point.acquired_at is not None),
        key=lambda item: item.acquired_at,
    )
    if acquired_at is None or not timed:
        return CalibrationCoefficients(
            zero_kev=float(np.median([point.zero_kev for point in points])),
            slope_kev_per_channel=float(
                np.median([point.slope_kev_per_channel for point in points])
            ),
        ), "median_no_time"
    if acquired_at <= timed[0].acquired_at:
        return CalibrationCoefficients(
            zero_kev=timed[0].zero_kev,
            slope_kev_per_channel=timed[0].slope_kev_per_channel,
        ), "clamped_before_first_cal"
    if acquired_at >= timed[-1].acquired_at:
        return CalibrationCoefficients(
            zero_kev=timed[-1].zero_kev,
            slope_kev_per_channel=timed[-1].slope_kev_per_channel,
        ), "clamped_after_last_cal"
    times = [point.acquired_at.timestamp() for point in timed]
    index = bisect_right(times, acquired_at.timestamp())
    left, right = timed[index - 1], timed[index]
    span = (right.acquired_at - left.acquired_at).total_seconds()
    if span <= 0:
        return CalibrationCoefficients(
            zero_kev=(left.zero_kev + right.zero_kev) / 2.0,
            slope_kev_per_channel=(left.slope_kev_per_channel + right.slope_kev_per_channel) / 2.0,
        ), "mean_equal_time"
    fraction = (acquired_at - left.acquired_at).total_seconds() / span
    zero = left.zero_kev + fraction * (right.zero_kev - left.zero_kev)
    slope = left.slope_kev_per_channel + fraction * (
        right.slope_kev_per_channel - left.slope_kev_per_channel
    )
    return CalibrationCoefficients(
        zero_kev=zero, slope_kev_per_channel=slope
    ), "interpolated_between_cal"


def list_batches(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT b.id, s.name AS sector, ss.code AS site_code, ss.name AS site, "
            "d.code AS detector, b.measurement_date, b.created_at, "
            "COALESCE(EXTRACT(YEAR FROM b.measurement_date), "
            "EXTRACT(YEAR FROM min(m.acquired_at)), EXTRACT(YEAR FROM b.created_at))::int "
            "AS survey_year, "
            "count(DISTINCT rb.sha256)::int AS measurement_count, "
            "count(DISTINCT m.id)::int AS imported_measurement_count, "
            "(count(DISTINCT m.id) - count(DISTINCT rb.sha256))::int AS duplicate_measurement_count, "
            "count(DISTINCT ce.id)::int AS calibration_count, "
            "(SELECT ar.status FROM analysis_run ar WHERE ar.batch_id = b.id "
            " ORDER BY ar.created_at DESC LIMIT 1) AS latest_analysis_status, "
            "(SELECT ar.created_at FROM analysis_run ar WHERE ar.batch_id = b.id "
            " ORDER BY ar.created_at DESC LIMIT 1) AS latest_analysis_at "
            "FROM import_batch b "
            "JOIN sector s ON s.id = b.sector_id "
            "JOIN survey_site ss ON ss.id = s.site_id "
            "JOIN detector_system d ON d.id = b.detector_id "
            "LEFT JOIN measurement_run mr ON mr.batch_id = b.id "
            "LEFT JOIN measurement m ON m.run_id = mr.id "
            "LEFT JOIN raw_file rf ON rf.id = m.raw_file_id "
            "LEFT JOIN raw_blob rb ON rb.id = rf.blob_id "
            "LEFT JOIN calibration_event ce ON ce.batch_id = b.id "
            "WHERE b.status = 'completed' "
            "GROUP BY b.id, s.name, ss.code, ss.name, d.code, b.measurement_date, b.created_at "
            "ORDER BY b.created_at DESC, s.name"
        )
    ).mappings()
    return [dict(row) for row in rows]


def list_batch_analysis_runs(db: Session, batch_id: str) -> dict[str, Any]:
    batch = db.execute(
        text("SELECT id FROM import_batch WHERE id = :batch"), {"batch": batch_id}
    ).scalar_one_or_none()
    if batch is None:
        raise HTTPException(404, "Партия сектора не найдена.")
    rows = db.execute(
        text(
            "SELECT ar.id, ar.status, ar.created_at, ar.completed_at, ar.algorithm_version, "
            "ap.name AS profile_name, ap.version AS profile_version, u.email AS created_by, "
            "COUNT(nr.id)::int AS result_count "
            "FROM analysis_run ar "
            "JOIN analysis_profile ap ON ap.id = ar.profile_id "
            "JOIN app_user u ON u.id = ar.created_by "
            "LEFT JOIN analysis_spectrum asp ON asp.analysis_run_id = ar.id AND asp.window_size = 1 "
            "LEFT JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
            "WHERE ar.batch_id = :batch "
            "GROUP BY ar.id, ap.name, ap.version, u.email "
            "ORDER BY ar.created_at DESC, ar.id DESC"
        ),
        {"batch": batch_id},
    ).mappings()
    return {"batch_id": batch_id, "items": [{**dict(row), "id": str(row["id"])} for row in rows]}


def _ensure_profile(db: Session, actor_user_id: str) -> str:
    profile_id = db.execute(
        text("SELECT id FROM analysis_profile WHERE name = :name AND version = :version"),
        {"name": PROFILE_NAME, "version": PROFILE_VERSION},
    ).scalar_one_or_none()
    if profile_id is not None:
        return str(profile_id)
    return str(
        db.execute(
            text(
                "INSERT INTO analysis_profile (name, version, parameters, created_by) "
                "VALUES (:name, :version, CAST(:parameters AS jsonb), :actor) RETURNING id"
            ),
            {
                "name": PROFILE_NAME,
                "version": PROFILE_VERSION,
                "parameters": _json(
                    {
                        "nuclides": ["Cs-137"],
                        "quantity": "net_count_rate_cps",
                        "method": "native_channel_joint_poisson",
                        "background_model": "shared_log_linear_rate",
                        "reference_method": "energy_grid_local_roi_equal_sidebands",
                        "reference_energy_kev": CS137_ENERGY_KEV,
                    }
                ),
                "actor": actor_user_id,
            },
        ).scalar_one()
    )


def run_analysis(
    db: Session,
    *,
    batch_id: str,
    actor_user_id: str,
    window_sizes: list[int],
    ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise HTTPException(503, "Обработка требует PostgreSQL/PostGIS.")
    if set(window_sizes) != {1}:
        raise HTTPException(
            422,
            "Сглаживание соседними спектрами отключено: оно искажает локальные пики.",
        )
    normalized_window_sizes = [1]

    batch = (
        db.execute(
            text(
                "SELECT b.id, b.detector_id, b.status, b.source_folder_name, "
                "sec.name AS sector, d.code AS detector_code, "
                "COALESCE((SELECT dc.factory_resolution_percent_662kev "
                " FROM detector_configuration dc WHERE dc.detector_id = b.detector_id "
                " ORDER BY dc.valid_from DESC LIMIT 1), 2.2) AS resolution_percent "
                "FROM import_batch b JOIN detector_system d ON d.id = b.detector_id "
                "JOIN sector sec ON sec.id = b.sector_id "
                "WHERE b.id = :batch"
            ),
            {"batch": batch_id},
        )
        .mappings()
        .one_or_none()
    )
    if batch is None:
        raise HTTPException(404, "Партия импорта не найдена.")
    if batch["status"] != "completed":
        raise HTTPException(409, "Обрабатывать можно только завершённую партию импорта.")

    try:
        measurements = list(
            db.execute(
                text(
                    "WITH unique_measurements AS ("
                    " SELECT DISTINCT ON (rb.sha256) m.id, m.run_id, m.sequence_no, "
                    " m.acquired_at, m.live_time_s, s.counts, mr.ordinal "
                    " FROM measurement m JOIN spectrum s ON s.measurement_id = m.id "
                    " JOIN measurement_run mr ON mr.id = m.run_id "
                    " JOIN raw_file rf ON rf.id = m.raw_file_id "
                    " JOIN raw_blob rb ON rb.id = rf.blob_id "
                    " WHERE mr.batch_id = :batch "
                    " ORDER BY rb.sha256, mr.ordinal, m.sequence_no, m.acquired_at NULLS LAST, m.id"
                    ") SELECT id, run_id, sequence_no, acquired_at, live_time_s, counts "
                    "FROM unique_measurements "
                    "ORDER BY ordinal, sequence_no, acquired_at NULLS LAST, id"
                ),
                {"batch": batch_id},
            ).mappings()
        )
        if not measurements:
            raise HTTPException(422, "В партии нет рабочих спектров.")

        imported_measurement_count = db.execute(
            text(
                "SELECT count(*) FROM measurement m JOIN measurement_run mr ON mr.id = m.run_id "
                "WHERE mr.batch_id = :batch"
            ),
            {"batch": batch_id},
        ).scalar_one()
        duplicate_measurement_count = int(imported_measurement_count) - len(measurements)

        acquired_values = [
            row["acquired_at"] for row in measurements if row["acquired_at"] is not None
        ]
        points, calibration_source_scope = _fit_calibrations(
            db,
            batch_id=batch_id,
        )
        if not points:
            points = _fit_lanthanum_blocks(
                measurements,
                batch_id=batch_id,
                sector=str(batch["sector"]),
                source_folder=str(batch["source_folder_name"]),
            )
            calibration_source_scope = "internal_lanthanum_blocks"
        if not points:
            raise HTTPException(
                422,
                "Не удалось построить калибровку: пригодных Cal нет, "
                "а внутренние линии LaBr3 не распознаны.",
            )
        fwhm_kev, resolution_quality = _derive_cs137_fwhm(
            points, float(batch["resolution_percent"])
        )
        profile_id = _ensure_profile(db, actor_user_id)
        calibration_values = [
            point.acquired_at for point in points if point.acquired_at is not None
        ]
        valid_from = (
            min(acquired_values + calibration_values)
            if acquired_values or calibration_values
            else datetime.now(UTC)
        )
        valid_to = (
            max(acquired_values + calibration_values)
            if acquired_values or calibration_values
            else None
        )
        if valid_to == valid_from:
            valid_to = None
        coefficients = {
            "kind": (
                "piecewise_linear_gain_zero_fixed"
                if calibration_source_scope == "current_batch_cal"
                else "piecewise_affine_internal_lanthanum"
            ),
            "reference_energy_kev": CS137_ENERGY_KEV,
            "source_scope": calibration_source_scope,
            "points": [_point_payload(point, batch_id) for point in points],
            "resolution_at_662kev": resolution_quality,
        }
        timed_points = [point for point in points if point.acquired_at is not None]
        nearest_gaps = (
            [
                min(abs((value - point.acquired_at).total_seconds()) for point in timed_points)
                for value in acquired_values
            ]
            if acquired_values and timed_points
            else []
        )
        own_calibrations = sum(point.source_kind == "cs137_cal" for point in points)
        calibration_quality = {
            "source_scope": calibration_source_scope,
            "accepted_calibrations": len(points),
            "target_batch_calibrations": own_calibrations,
            "internal_lanthanum_points": sum(
                point.source_kind == "la138_internal" for point in points
            ),
            "external_batch_calibrations": 0,
            "max_reduced_deviance": max(_point_reduced_deviance(point) for point in points),
            "nearest_calibration_max_gap_s": max(nearest_gaps) if nearest_gaps else None,
            "nearest_calibration_median_gap_s": float(np.median(nearest_gaps))
            if nearest_gaps
            else None,
            "resolution_at_662kev": resolution_quality,
        }
        model_id = str(
            db.execute(
                text(
                    "INSERT INTO calibration_model "
                    "(detector_id, batch_id, algorithm_version, valid_from, valid_to, coefficients, quality) "
                    "VALUES (:detector, :batch, :algorithm, :valid_from, :valid_to, "
                    "CAST(:coefficients AS jsonb), CAST(:quality AS jsonb)) RETURNING id"
                ),
                {
                    "detector": batch["detector_id"],
                    "batch": batch_id,
                    "algorithm": CALIBRATION_VERSION,
                    "valid_from": valid_from,
                    "valid_to": valid_to,
                    "coefficients": _json(coefficients),
                    "quality": _json(calibration_quality),
                },
            ).scalar_one()
        )
        parameters = {
            "nuclides": ["Cs-137"],
            "window_sizes": normalized_window_sizes,
            "max_adjacent_gap_s": 30.0,
            "energy_grid_kev": {"start": 0.0, "stop": 900.0, "step": 1.0},
            "false_positive_probability": 0.05,
            "false_negative_probability": 0.05,
            "calibration_source_scope": calibration_source_scope,
            "primary_method": "native_channel_joint_poisson",
            "reference_method": "energy_grid_local_roi_equal_sidebands",
            "fwhm_kev_662": fwhm_kev,
            "fwhm_source": resolution_quality["source"],
        }
        run_id = str(
            db.execute(
                text(
                    "INSERT INTO analysis_run "
                    "(batch_id, profile_id, calibration_model_id, algorithm_version, "
                    "resolution_model_version, parameters, status, created_by) "
                    "VALUES (:batch, :profile, :model, :algorithm, :resolution, "
                    "CAST(:parameters AS jsonb), 'running', :actor) RETURNING id"
                ),
                {
                    "batch": batch_id,
                    "profile": profile_id,
                    "model": model_id,
                    "algorithm": ALGORITHM_VERSION,
                    "resolution": RESOLUTION_MODEL_VERSION,
                    "parameters": _json(parameters),
                    "actor": actor_user_id,
                },
            ).scalar_one()
        )
        if calibration_source_scope == "internal_lanthanum_blocks":
            db.execute(
                text(
                    "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
                    "VALUES ('analysis_run', :run, :code, :severity, CAST(:details AS jsonb))"
                ),
                {
                    "run": run_id,
                    "code": "INTERNAL_LANTHANUM_SELF_CALIBRATION",
                    "severity": "warning",
                    "details": _json(calibration_quality),
                },
            )
        if resolution_quality["source"] == "factory_resolution_prior":
            db.execute(
                text(
                    "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
                    "VALUES ('analysis_run', :run, 'FWHM_FACTORY_PRIOR_USED', "
                    "'warning', CAST(:details AS jsonb))"
                ),
                {"run": run_id, "details": _json(resolution_quality)},
            )
        if duplicate_measurement_count:
            db.execute(
                text(
                    "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
                    "VALUES ('analysis_run', :run, 'DUPLICATE_MEASUREMENTS_EXCLUDED', "
                    "'warning', CAST(:details AS jsonb))"
                ),
                {
                    "run": run_id,
                    "details": _json({"count": duplicate_measurement_count}),
                },
            )
        if (
            calibration_quality["nearest_calibration_max_gap_s"] is not None
            and calibration_quality["nearest_calibration_max_gap_s"] > 86400
        ):
            db.execute(
                text(
                    "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
                    "VALUES ('analysis_run', :run, 'CALIBRATION_TIME_GAP_OVER_24H', "
                    "'warning', CAST(:details AS jsonb))"
                ),
                {
                    "run": run_id,
                    "details": _json(
                        {"max_gap_s": calibration_quality["nearest_calibration_max_gap_s"]}
                    ),
                },
            )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    try:
        grouped: dict[str, list[Any]] = {}
        for row in measurements:
            grouped.setdefault(str(row["run_id"]), []).append(row)

        result_count = detected_count = 0
        poisson_fallback_count = 0
        poisson_roi_differences: list[float] = []
        interpolation_counts: dict[str, int] = {}
        for rows in grouped.values():
            inputs: list[WindowInput] = []
            rows_by_id = {str(row["id"]): row for row in rows}
            calibrations_by_id: dict[str, CalibrationCoefficients] = {}
            fallback_time = datetime(1970, 1, 1, tzinfo=UTC)
            for index, row in enumerate(rows):
                acquired_at = row["acquired_at"] or fallback_time + timedelta(seconds=index * 10)
                calibration, interpolation = _calibration_at(points, row["acquired_at"])
                calibrations_by_id[str(row["id"])] = calibration
                interpolation_counts[interpolation] = interpolation_counts.get(interpolation, 0) + 1
                aligned = rebin_counts_to_energy(
                    row["counts"],
                    calibration,
                    ENERGY_EDGES_KEV,
                )
                inputs.append(
                    WindowInput(
                        measurement_id=str(row["id"]),
                        acquired_at=acquired_at,
                        live_time_s=float(row["live_time_s"]),
                        energy_counts=aligned,
                    )
                )
            rolling_by_window = [
                (
                    window_size,
                    centered_rolling_spectra(
                        inputs,
                        window_size=window_size,
                        max_adjacent_gap_s=30.0,
                    ),
                )
                for window_size in normalized_window_sizes
            ]
            baseline_results: dict[str, tuple[NeighborEstimate, dict[str, Any], float]] = {}
            for window_size, rolling in rolling_by_window:
                for item in rolling:
                    roi_estimate = estimate_peak_roi_cps(
                        item.summed_counts,
                        ENERGY_EDGES_KEV,
                        live_time_s=item.summed_live_time_s,
                        energy_kev=CS137_ENERGY_KEV,
                        fwhm_kev=fwhm_kev,
                    )
                    poisson_error: str | None = None
                    if window_size > 1:
                        sources = [
                            baseline_results[item_id] for item_id in item.support_measurement_ids
                        ]
                        total_live = sum(source[2] for source in sources)
                        estimate = (
                            sum(source[0].estimated_cps * source[2] for source in sources)
                            / total_live
                        )
                        uncertainty = (
                            sqrt(
                                sum(
                                    (source[0].standard_uncertainty_cps * source[2]) ** 2
                                    for source in sources
                                )
                            )
                            / total_live
                        )
                        k_alpha = 1.6448536269514722
                        threshold = k_alpha * uncertainty
                        limit = 2.0 * k_alpha * uncertainty
                        significance = estimate / uncertainty if uncertainty > 0 else 0.0
                        primary = NeighborEstimate(
                            estimated_cps=estimate,
                            standard_uncertainty_cps=uncertainty,
                            decision_threshold_cps=threshold,
                            detection_limit_cps=limit,
                            detected=significance > k_alpha and estimate > 0.0,
                        )
                        heterogeneity = sum(
                            (
                                (source[0].estimated_cps - estimate)
                                / max(source[0].standard_uncertainty_cps, 1e-9)
                            )
                            ** 2
                            for source in sources
                        ) / max(1, len(sources) - 1)
                        input_flags = sorted(
                            {flag for source in sources for flag in source[1].get("qc_flags", [])}
                        )
                        qc_flags = list(input_flags)
                        if heterogeneity > 2.5:
                            qc_flags.append("NEIGHBOR_HETEROGENEITY_HIGH")
                        centroids = [
                            float(source[1].get("centroid_energy_kev", CS137_ENERGY_KEV))
                            for source in sources
                        ]
                        quality = {
                            "method": "live_time_weighted_neighbor_smoothing",
                            "input_method": "native_channel_joint_poisson",
                            "decision_rule": "combined_estimate_over_one_sided_threshold",
                            "characteristic_limits_method": "independent_uncertainty_propagation",
                            "centroid_energy_kev": sum(centroids) / len(centroids),
                            "centroid_shift_kev": sum(centroids) / len(centroids)
                            - CS137_ENERGY_KEV,
                            "fwhm_kev": fwhm_kev,
                            "fitted_peak_counts": estimate * total_live,
                            "gross_counts": sum(
                                float(source[1].get("gross_counts", 0.0)) for source in sources
                            ),
                            "fitted_background_counts": sum(
                                float(source[1].get("fitted_background_counts", 0.0))
                                for source in sources
                            ),
                            "likelihood_ratio_q0": significance**2,
                            "significance_sigma": significance,
                            "reduced_deviance": heterogeneity,
                            "neighbor_heterogeneity_chi2": heterogeneity,
                            "fit_start_kev": CS137_ENERGY_KEV - 5.0 * fwhm_kev,
                            "fit_end_kev": CS137_ENERGY_KEV + 5.0 * fwhm_kev,
                            "support_count": len(sources),
                            "background_cps_per_kev": [
                                float((source[1].get("background_cps_per_kev") or [0.0])[0])
                                for source in sources
                            ],
                            "background_log_slopes": [
                                float((source[1].get("background_log_slopes") or [0.0])[0])
                                for source in sources
                            ],
                            "roi_reference": asdict(roi_estimate),
                            "roi_start_kev": roi_estimate.roi_start_kev,
                            "roi_end_kev": roi_estimate.roi_end_kev,
                            "left_sideband_kev": roi_estimate.left_sideband_kev,
                            "right_sideband_kev": roi_estimate.right_sideband_kev,
                            "qc_flags": qc_flags,
                        }
                        poisson_roi_differences.append(estimate - roi_estimate.estimated_cps)
                    else:
                        try:
                            poisson_fit = fit_cs137_poisson_window(
                                [
                                    NativeSpectrumInput(
                                        counts=rows_by_id[measurement_id]["counts"],
                                        live_time_s=float(
                                            rows_by_id[measurement_id]["live_time_s"]
                                        ),
                                        calibration=calibrations_by_id[measurement_id],
                                        measurement_id=measurement_id,
                                    )
                                    for measurement_id in item.support_measurement_ids
                                ],
                                fwhm_kev=fwhm_kev,
                                initial_cps=max(0.0, roi_estimate.estimated_cps),
                            )
                            primary = poisson_fit
                            quality = asdict(poisson_fit)
                            for key in (
                                "estimated_cps",
                                "standard_uncertainty_cps",
                                "decision_threshold_cps",
                                "detection_limit_cps",
                                "detected",
                            ):
                                quality.pop(key)
                            quality.update(
                                method="native_channel_joint_poisson",
                                background_model="shared_log_linear_rate",
                                decision_rule="one_sided_likelihood_ratio_q0",
                                characteristic_limits_method="local_curvature_gaussian_approximation",
                                roi_reference=asdict(roi_estimate),
                                roi_start_kev=roi_estimate.roi_start_kev,
                                roi_end_kev=roi_estimate.roi_end_kev,
                                left_sideband_kev=roi_estimate.left_sideband_kev,
                                right_sideband_kev=roi_estimate.right_sideband_kev,
                            )
                            poisson_roi_differences.append(
                                poisson_fit.estimated_cps - roi_estimate.estimated_cps
                            )
                            qc_flags = []
                            if poisson_fit.reduced_deviance > 2.5:
                                qc_flags.append("POISSON_REDUCED_DEVIANCE_HIGH")
                            if abs(poisson_fit.centroid_shift_kev) > 0.5 * fwhm_kev:
                                qc_flags.append("CS137_CENTROID_SHIFT_LARGE")
                            disagreement_uncertainty = sqrt(
                                poisson_fit.standard_uncertainty_cps**2
                                + roi_estimate.standard_uncertainty_cps**2
                            )
                            if abs(poisson_fit.estimated_cps - roi_estimate.estimated_cps) > max(
                                3.0 * disagreement_uncertainty, 1.0
                            ):
                                qc_flags.append("POISSON_ROI_DISAGREEMENT")
                            quality["qc_flags"] = qc_flags
                        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
                            poisson_error = str(exc)
                            poisson_fallback_count += 1
                            primary = roi_estimate
                            quality = asdict(roi_estimate)
                            for key in (
                                "estimated_cps",
                                "standard_uncertainty_cps",
                                "decision_threshold_cps",
                                "detection_limit_cps",
                                "detected",
                            ):
                                quality.pop(key)
                            quality.update(
                                method="energy_grid_local_roi_fallback",
                                poisson_error=poisson_error,
                                qc_flags=["POISSON_FIT_FAILED"],
                            )
                        baseline_results[item.anchor_measurement_id] = (
                            NeighborEstimate(
                                estimated_cps=primary.estimated_cps,
                                standard_uncertainty_cps=primary.standard_uncertainty_cps,
                                decision_threshold_cps=primary.decision_threshold_cps,
                                detection_limit_cps=primary.detection_limit_cps,
                                detected=primary.detected,
                            ),
                            quality,
                            item.summed_live_time_s,
                        )
                    spectrum_id = str(
                        db.execute(
                            text(
                                "INSERT INTO analysis_spectrum "
                                "(analysis_run_id, anchor_measurement_id, window_size, "
                                "support_measurement_ids, summed_live_time_s, fit_quality) "
                                "VALUES (:run, :anchor, :window, CAST(:support AS uuid[]), :live, "
                                "CAST(:quality AS jsonb)) RETURNING id"
                            ),
                            {
                                "run": run_id,
                                "anchor": item.anchor_measurement_id,
                                "window": window_size,
                                "support": list(item.support_measurement_ids),
                                "live": item.summed_live_time_s,
                                "quality": _json(
                                    {
                                        "method": quality["method"],
                                        "background_model": quality.get("background_model"),
                                        "reference_method": "energy_grid_local_roi_equal_sidebands",
                                        "fwhm_kev": fwhm_kev,
                                        "fwhm_source": resolution_quality["source"],
                                        "support_count": len(item.support_measurement_ids),
                                        "poisson_fallback": poisson_error is not None,
                                    }
                                ),
                            },
                        ).scalar_one()
                    )
                    db.execute(
                        text(
                            "INSERT INTO nuclide_result "
                            "(analysis_spectrum_id, nuclide, estimated_cps, standard_uncertainty_cps, "
                            "decision_threshold_cps, detection_limit_cps, detected, fit_quality) "
                            "VALUES (:spectrum, 'Cs-137', :estimate, :uncertainty, :threshold, "
                            ":limit, :detected, CAST(:quality AS jsonb))"
                        ),
                        {
                            "spectrum": spectrum_id,
                            "estimate": primary.estimated_cps,
                            "uncertainty": primary.standard_uncertainty_cps,
                            "threshold": primary.decision_threshold_cps,
                            "limit": primary.detection_limit_cps,
                            "detected": primary.detected,
                            "quality": _json(quality),
                        },
                    )
                    result_count += 1
                    detected_count += int(primary.detected)

        if poisson_fallback_count:
            db.execute(
                text(
                    "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
                    "VALUES ('analysis_run', :run, 'POISSON_FIT_FALLBACK', "
                    "'warning', CAST(:details AS jsonb))"
                ),
                {
                    "run": run_id,
                    "details": _json(
                        {"count": poisson_fallback_count, "result_count": result_count}
                    ),
                },
            )

        db.execute(
            text(
                "UPDATE analysis_run SET status = 'completed', completed_at = now() WHERE id = :id"
            ),
            {"id": run_id},
        )
        db.execute(
            text(
                "INSERT INTO audit_event "
                "(actor_user_id, action, entity_type, entity_id, after_data, algorithm_version, ip, user_agent) "
                "VALUES (:actor, 'analysis.run', 'analysis_run', :run, CAST(:data AS jsonb), "
                ":algorithm, CAST(:ip AS inet), :agent)"
            ),
            {
                "actor": actor_user_id,
                "run": run_id,
                "data": _json(
                    {
                        "batch_id": batch_id,
                        "result_count": result_count,
                        "detected_count": detected_count,
                        "calibration_assignment": interpolation_counts,
                        "poisson_fit_fallback_count": poisson_fallback_count,
                        "poisson_minus_roi_cps": {
                            "mean": (
                                float(np.mean(poisson_roi_differences))
                                if poisson_roi_differences
                                else None
                            ),
                            "median": (
                                float(np.median(poisson_roi_differences))
                                if poisson_roi_differences
                                else None
                            ),
                            "mean_absolute": (
                                float(np.mean(np.abs(poisson_roi_differences)))
                                if poisson_roi_differences
                                else None
                            ),
                        },
                    }
                ),
                "algorithm": ALGORITHM_VERSION,
                "ip": ip,
                "agent": user_agent,
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        db.execute(
            text(
                "UPDATE analysis_run SET status = 'failed', completed_at = now(), "
                "parameters = parameters || CAST(:failure AS jsonb) WHERE id = :id"
            ),
            {"id": run_id, "failure": _json({"failure": str(exc)})},
        )
        db.commit()
        raise

    return get_analysis_run(db, run_id)


def get_analysis_run(db: Session, run_id: str) -> dict[str, Any]:
    run = (
        db.execute(
            text(
                "SELECT ar.id, ar.batch_id, ar.calibration_model_id, ar.status, ar.algorithm_version, "
                "ar.resolution_model_version, ar.parameters, ar.created_at, ar.completed_at, "
                "s.name AS sector, ss.name AS site, d.code AS detector, ap.name AS profile_name, "
                "ap.version AS profile_version "
                "FROM analysis_run ar JOIN import_batch b ON b.id = ar.batch_id "
                "JOIN sector s ON s.id = b.sector_id JOIN survey_site ss ON ss.id = s.site_id "
                "JOIN detector_system d ON d.id = b.detector_id "
                "JOIN analysis_profile ap ON ap.id = ar.profile_id WHERE ar.id = :run"
            ),
            {"run": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if run is None:
        raise HTTPException(404, "Запуск анализа не найден.")
    summary_rows = list(
        db.execute(
            text(
                "SELECT asp.window_size, count(*)::int AS result_count, "
                "count(*) FILTER (WHERE nr.detected)::int AS detected_count, "
                "avg(nr.estimated_cps) AS mean_cps, min(nr.estimated_cps) AS min_cps, "
                "max(nr.estimated_cps) AS max_cps, avg(nr.standard_uncertainty_cps) AS mean_uncertainty_cps, "
                "avg((nr.fit_quality #>> '{roi_reference,estimated_cps}')::double precision) AS mean_roi_cps, "
                "avg(nr.estimated_cps - (nr.fit_quality #>> '{roi_reference,estimated_cps}')::double precision) "
                "AS mean_poisson_minus_roi_cps, "
                "avg(abs(nr.estimated_cps - (nr.fit_quality #>> '{roi_reference,estimated_cps}')::double precision)) "
                "AS mean_absolute_poisson_roi_difference_cps, "
                "count(*) FILTER (WHERE nr.fit_quality->>'method' = 'energy_grid_local_roi_fallback')::int "
                "AS poisson_fallback_count, "
                "count(*) FILTER (WHERE jsonb_array_length(COALESCE(nr.fit_quality->'qc_flags', '[]'::jsonb)) > 0)::int "
                "AS fit_qc_count "
                "FROM analysis_spectrum asp JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
                "WHERE asp.analysis_run_id = :run GROUP BY asp.window_size ORDER BY asp.window_size"
            ),
            {"run": run_id},
        ).mappings()
    )
    window_summaries = [dict(item) for item in summary_rows]
    summary = next(
        (item for item in window_summaries if item["window_size"] == 1),
        window_summaries[0] if window_summaries else {},
    )
    comparison_rows = db.execute(
        text(
            "WITH results AS ("
            " SELECT asp.anchor_measurement_id, asp.window_size, nr.estimated_cps, "
            " nr.standard_uncertainty_cps, nr.detected "
            " FROM analysis_spectrum asp JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
            " WHERE asp.analysis_run_id = :run"
            "), baseline AS ("
            " SELECT * FROM results WHERE window_size = 1"
            ") SELECT r.window_size, count(*)::int AS compared_count, "
            "avg(r.estimated_cps - b.estimated_cps) AS mean_difference_cps, "
            "avg(abs(r.estimated_cps - b.estimated_cps)) AS mean_absolute_difference_cps, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY abs(r.estimated_cps - b.estimated_cps)) "
            "AS p95_absolute_difference_cps, "
            "count(*) FILTER (WHERE r.detected <> b.detected)::int AS changed_detection_count, "
            "avg(r.standard_uncertainty_cps) AS mean_uncertainty_cps, "
            "avg(b.standard_uncertainty_cps) AS baseline_mean_uncertainty_cps "
            "FROM results r JOIN baseline b USING (anchor_measurement_id) "
            "WHERE r.window_size <> 1 GROUP BY r.window_size ORDER BY r.window_size"
        ),
        {"run": run_id},
    ).mappings()
    return {
        **dict(run),
        "summary": summary,
        "window_summaries": window_summaries,
        "window_comparison": [dict(item) for item in comparison_rows],
    }


def get_calibration_diagnostics(db: Session, run_id: str) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "SELECT cm.id, cm.algorithm_version, cm.valid_from, cm.valid_to, "
                "cm.coefficients, cm.quality, d.code AS detector, ar.batch_id "
                "FROM analysis_run ar JOIN calibration_model cm ON cm.id = ar.calibration_model_id "
                "JOIN detector_system d ON d.id = cm.detector_id WHERE ar.id = :run"
            ),
            {"run": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Диагностика калибровки для запуска не найдена.")
    qc_rows = db.execute(
        text(
            "SELECT code, severity, details FROM qc_event "
            "WHERE entity_type = 'analysis_run' AND entity_id = :run ORDER BY created_at"
        ),
        {"run": run_id},
    ).mappings()
    result = dict(row)
    result["qc"] = [dict(item) for item in qc_rows]
    return result


def list_analysis_spectra(db: Session, run_id: str) -> dict[str, Any]:
    exists = db.execute(
        text("SELECT 1 FROM analysis_run WHERE id = :run"),
        {"run": run_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(404, "Запуск анализа не найден.")
    rows = db.execute(
        text(
            "SELECT asp.id, asp.anchor_measurement_id, asp.window_size, "
            "cardinality(asp.support_measurement_ids)::int AS support_count, "
            "asp.summed_live_time_s, m.sequence_no, m.acquired_at, "
            "rf.original_filename, nr.estimated_cps, nr.standard_uncertainty_cps, "
            "nr.decision_threshold_cps, nr.detection_limit_cps, nr.detected "
            "FROM analysis_spectrum asp "
            "JOIN measurement m ON m.id = asp.anchor_measurement_id "
            "JOIN raw_file rf ON rf.id = m.raw_file_id "
            "JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
            "WHERE asp.analysis_run_id = :run AND asp.window_size = 1 "
            "ORDER BY m.acquired_at NULLS LAST, m.sequence_no NULLS LAST, asp.id"
        ),
        {"run": run_id},
    ).mappings()
    items = [dict(row) for row in rows]
    return {"run_id": run_id, "total": len(items), "items": items}


def _payload_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _calibration_at_payload(
    points: list[dict[str, Any]], acquired_at: datetime | None
) -> tuple[CalibrationCoefficients, str]:
    calibration_points = [
        CalibrationPoint(
            event_id=str(point.get("calibration_reference_id", "detail")),
            batch_id=str(point.get("batch_id", "")),
            sector=str(point.get("sector", "")),
            source_folder=str(point.get("source_folder", "")),
            source_kind=str(point.get("source_kind", "unknown")),
            acquired_at=_payload_datetime(point.get("acquired_at")),
            zero_kev=float(point["zero_kev"]),
            slope_kev_per_channel=float(point["slope_kev_per_channel"]),
            fit={},
        )
        for point in points
        if point.get("zero_kev") is not None and point.get("slope_kev_per_channel") is not None
    ]
    if not calibration_points:
        raise HTTPException(500, "В модели запуска нет пригодных коэффициентов калибровки.")
    return _calibration_at(calibration_points, acquired_at)


def get_analysis_spectrum_detail(
    db: Session,
    run_id: str,
    analysis_spectrum_id: str,
) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "SELECT asp.id, asp.anchor_measurement_id, asp.window_size, "
                "asp.support_measurement_ids, asp.summed_live_time_s, asp.fit_quality AS analysis_quality, "
                "m.sequence_no, m.acquired_at, m.live_time_s, m.total_counts, "
                "rf.original_filename, rf.relative_path, s.counts AS anchor_counts, "
                "loc.raw_latitude, loc.raw_longitude, loc.elevation_m, loc.source AS location_source, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE ST_Y(loc.point) END AS latitude, "
                "CASE WHEN loc.point IS NULL THEN NULL ELSE ST_X(loc.point) END AS longitude, "
                "nr.nuclide, nr.estimated_cps, nr.standard_uncertainty_cps, "
                "nr.decision_threshold_cps, nr.detection_limit_cps, nr.detected, "
                "nr.fit_quality AS result_quality, cm.coefficients, cm.algorithm_version AS calibration_version, "
                "ar.algorithm_version, ar.resolution_model_version, ar.parameters "
                "FROM analysis_spectrum asp "
                "JOIN analysis_run ar ON ar.id = asp.analysis_run_id "
                "JOIN calibration_model cm ON cm.id = ar.calibration_model_id "
                "JOIN measurement m ON m.id = asp.anchor_measurement_id "
                "JOIN spectrum s ON s.measurement_id = m.id "
                "JOIN raw_file rf ON rf.id = m.raw_file_id "
                "LEFT JOIN location loc ON loc.id = m.location_id "
                "JOIN nuclide_result nr ON nr.analysis_spectrum_id = asp.id "
                "WHERE asp.analysis_run_id = :run AND asp.id = :spectrum"
            ),
            {"run": run_id, "spectrum": analysis_spectrum_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Результат спектра в этом запуске не найден.")

    support_ids = [str(item) for item in row["support_measurement_ids"]]
    support_rows = list(
        db.execute(
            text(
                "SELECT u.support_order::int, m.id, m.sequence_no, m.acquired_at, "
                "m.live_time_s, m.total_counts, s.counts, rf.original_filename "
                "FROM unnest(CAST(:support AS uuid[])) WITH ORDINALITY AS u(id, support_order) "
                "JOIN measurement m ON m.id = u.id "
                "JOIN spectrum s ON s.measurement_id = m.id "
                "JOIN raw_file rf ON rf.id = m.raw_file_id "
                "ORDER BY u.support_order"
            ),
            {"support": support_ids},
        ).mappings()
    )
    coefficients = row["coefficients"] or {}
    points = list(coefficients.get("points") or [])
    summed_counts = np.zeros(ENERGY_EDGES_KEV.size - 1, dtype=float)
    support_payload: list[dict[str, Any]] = []
    for support in support_rows:
        calibration, assignment = _calibration_at_payload(points, support["acquired_at"])
        summed_counts += rebin_counts_to_energy(support["counts"], calibration, ENERGY_EDGES_KEV)
        support_payload.append(
            {
                "measurement_id": str(support["id"]),
                "sequence_no": support["sequence_no"],
                "acquired_at": support["acquired_at"],
                "live_time_s": support["live_time_s"],
                "total_counts": support["total_counts"],
                "original_filename": support["original_filename"],
                "zero_kev": calibration.zero_kev,
                "slope_kev_per_channel": calibration.slope_kev_per_channel,
                "calibration_assignment": assignment,
            }
        )

    anchor_calibration, anchor_assignment = _calibration_at_payload(points, row["acquired_at"])
    result_quality = row["result_quality"] or {}
    poisson_model: dict[str, Any] | None = None
    if result_quality.get("method") in {
        "native_channel_joint_poisson",
        "live_time_weighted_neighbor_smoothing",
    }:
        centers = (ENERGY_EDGES_KEV[:-1] + ENERGY_EDGES_KEV[1:]) / 2.0
        widths = np.diff(ENERGY_EDGES_KEV)
        centroid = float(result_quality["centroid_energy_kev"])
        fwhm = float(result_quality["fwhm_kev"])
        sigma = fwhm / 2.354820045
        peak_probability = ndtr((ENERGY_EDGES_KEV[1:] - centroid) / sigma) - ndtr(
            (ENERGY_EDGES_KEV[:-1] - centroid) / sigma
        )
        peak_model = (
            float(row["estimated_cps"]) * float(row["summed_live_time_s"]) * peak_probability
        )
        background_model = np.zeros_like(centers)
        background_rates = result_quality.get("background_cps_per_kev") or []
        background_slopes = result_quality.get("background_log_slopes") or []
        for index, support in enumerate(support_payload):
            if index >= len(background_rates) or index >= len(background_slopes):
                break
            background_model += (
                float(support["live_time_s"])
                * widths
                * float(background_rates[index])
                * np.exp(float(background_slopes[index]) * (centers - CS137_ENERGY_KEV) / fwhm)
            )
        poisson_model = {
            "expected_counts": (peak_model + background_model).tolist(),
            "peak_counts": peak_model.tolist(),
            "background_counts": background_model.tolist(),
        }
    return {
        "id": str(row["id"]),
        "run_id": run_id,
        "window_size": row["window_size"],
        "summed_live_time_s": row["summed_live_time_s"],
        "analysis_quality": row["analysis_quality"],
        "algorithm_version": row["algorithm_version"],
        "resolution_model_version": row["resolution_model_version"],
        "calibration_version": row["calibration_version"],
        "parameters": row["parameters"],
        "anchor": {
            "measurement_id": str(row["anchor_measurement_id"]),
            "sequence_no": row["sequence_no"],
            "acquired_at": row["acquired_at"],
            "live_time_s": row["live_time_s"],
            "total_counts": row["total_counts"],
            "original_filename": row["original_filename"],
            "relative_path": row["relative_path"],
            "counts": row["anchor_counts"],
            "zero_kev": anchor_calibration.zero_kev,
            "slope_kev_per_channel": anchor_calibration.slope_kev_per_channel,
            "calibration_assignment": anchor_assignment,
            "location": {
                "latitude": row["latitude"],
                "longitude": row["longitude"],
                "raw_latitude": row["raw_latitude"],
                "raw_longitude": row["raw_longitude"],
                "elevation_m": row["elevation_m"],
                "source": row["location_source"],
            },
        },
        "support": support_payload,
        "energy_edges_kev": ENERGY_EDGES_KEV.tolist(),
        "summed_energy_counts": summed_counts.tolist(),
        "poisson_model": poisson_model,
        "result": {
            "nuclide": row["nuclide"],
            "estimated_cps": row["estimated_cps"],
            "standard_uncertainty_cps": row["standard_uncertainty_cps"],
            "decision_threshold_cps": row["decision_threshold_cps"],
            "detection_limit_cps": row["detection_limit_cps"],
            "detected": row["detected"],
            "fit_quality": result_quality,
        },
    }
