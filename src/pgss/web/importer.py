from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from pgss.domain import FileRole, SpectrumRecord
from pgss.web.models import StagedImport, utcnow
from pgss.web.staging import preview_stage


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _one(db: Session, statement: str, parameters: dict[str, Any]) -> str:
    value = db.execute(text(statement), parameters).scalar_one()
    return str(value)


def _normalized_sector(value: str) -> str:
    normalized = re.sub(r"\s+", " ", value.strip()).casefold()
    if not normalized:
        raise HTTPException(422, "Название сектора не заполнено.")
    return normalized


def _aware(value: datetime | None, timezone_name: str) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=ZoneInfo(timezone_name))


def _claims(record: SpectrumRecord) -> dict[str, Any]:
    result = asdict(record.filename_claims)
    result["acquired_at"] = (
        record.filename_claims.acquired_at.isoformat()
        if record.filename_claims.acquired_at
        else None
    )
    return result


def _raw_blob(db: Session, record_path: Path, sha256_hex: str) -> str:
    content = record_path.read_bytes()
    digest = bytes.fromhex(sha256_hex)
    db.execute(
        text(
            "INSERT INTO raw_blob (sha256, byte_size, content) "
            "VALUES (:sha, :size, :content) ON CONFLICT (sha256) DO NOTHING"
        ),
        {"sha": digest, "size": len(content), "content": content},
    )
    return _one(db, "SELECT id FROM raw_blob WHERE sha256 = :sha", {"sha": digest})


def _insert_raw_file(
    db: Session,
    batch_id: str,
    relative_path: str,
    path: Path,
    role: str,
    format_name: str | None,
    sha256_hex: str,
    claims: dict[str, Any] | None = None,
) -> str:
    blob_id = _raw_blob(db, path, sha256_hex)
    return _one(
        db,
        "INSERT INTO raw_file "
        "(batch_id, blob_id, relative_path, original_filename, role, format, filename_claims) "
        "VALUES (:batch, :blob, :relative, :name, :role, :format, CAST(:claims AS jsonb)) "
        "RETURNING id",
        {
            "batch": batch_id,
            "blob": blob_id,
            "relative": relative_path,
            "name": path.name,
            "role": role,
            "format": format_name,
            "claims": _json(claims or {}),
        },
    )


def _insert_qc(db: Session, entity_id: str, code: str, details: dict[str, Any] | None = None) -> None:
    severity = "error" if code in {"UNEXPECTED_CHANNEL_COUNT"} else "warning"
    db.execute(
        text(
            "INSERT INTO qc_event (entity_type, entity_id, code, severity, details) "
            "VALUES ('raw_file', :entity, :code, :severity, CAST(:details AS jsonb))"
        ),
        {"entity": entity_id, "code": code, "severity": severity, "details": _json(details or {})},
    )


def _insert_record(
    db: Session,
    batch_id: str,
    run_id: str | None,
    sequence_no: int | None,
    record: SpectrumRecord,
    relative_path: str,
    timezone_name: str,
) -> None:
    raw_id = _insert_raw_file(
        db,
        batch_id,
        relative_path,
        record.path,
        record.role.value,
        record.format.value,
        record.sha256,
        _claims(record),
    )
    for flag in record.qc_flags:
        _insert_qc(db, raw_id, flag)

    acquired_at = _aware(record.acquired_at, timezone_name)
    if record.role == FileRole.CALIBRATION:
        db.execute(
            text(
                "INSERT INTO calibration_event "
                "(batch_id, raw_file_id, acquired_at, counts, live_time_s, qc_status) "
                "VALUES (:batch, :raw, :acquired, :counts, :live, :qc)"
            ),
            {
                "batch": batch_id,
                "raw": raw_id,
                "acquired": acquired_at,
                "counts": list(record.counts),
                "live": record.live_time_s,
                "qc": "warning" if record.qc_flags else "unfitted",
            },
        )
        return

    location_id = None
    if record.location is not None:
        location_id = _one(
            db,
            "INSERT INTO location "
            "(raw_latitude, raw_longitude, point, elevation_m, source, quality_flags) "
            "VALUES (:raw_lat, :raw_lon, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), "
            ":elevation, 'embedded', ARRAY[]::text[]) RETURNING id",
            {
                "raw_lat": record.location.raw_latitude,
                "raw_lon": record.location.raw_longitude,
                "lat": record.location.latitude,
                "lon": record.location.longitude,
                "elevation": record.location.elevation_m,
            },
        )
    calibration = asdict(record.reported_calibration)
    measurement_id = _one(
        db,
        "INSERT INTO measurement "
        "(raw_file_id, run_id, sequence_no, acquired_at, live_time_s, real_time_s, "
        "total_counts, reported_calibration, location_id, metadata) "
        "VALUES (:raw, :run, :sequence, :acquired, :live, :real, :total, "
        "CAST(:calibration AS jsonb), :location, CAST(:metadata AS jsonb)) RETURNING id",
        {
            "raw": raw_id,
            "run": run_id,
            "sequence": sequence_no,
            "acquired": acquired_at,
            "live": record.live_time_s,
            "real": record.real_time_s,
            "total": record.total_counts,
            "calibration": _json(calibration),
            "location": location_id,
            "metadata": _json(record.metadata),
        },
    )
    db.execute(
        text(
            "INSERT INTO spectrum (measurement_id, channel_offset, counts) "
            "VALUES (:measurement, :offset, :counts)"
        ),
        {
            "measurement": measurement_id,
            "offset": int(record.metadata.get("channel_offset", 0)),
            "counts": list(record.counts),
        },
    )


def _measurement_groups(records: list[SpectrumRecord]) -> list[list[SpectrumRecord]]:
    earliest = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(
        records,
        key=lambda item: (
            item.acquired_at.replace(tzinfo=UTC) if item.acquired_at else earliest,
            item.path.name.casefold(),
        ),
    )
    groups: list[list[SpectrumRecord]] = []
    for record in ordered:
        if not groups:
            groups.append([record])
            continue
        previous = groups[-1][-1].acquired_at
        current = record.acquired_at
        gap = (current - previous).total_seconds() if current and previous else 0
        if gap > 60 or gap < 0:
            groups.append([record])
        else:
            groups[-1].append(record)
    return groups


def confirm_import(
    db: Session,
    stage: StagedImport,
    staging_root: str | Path,
    actor_user_id: str,
    payload: dict[str, Any],
    *,
    ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        raise HTTPException(503, "Подтверждение импорта требует PostgreSQL/PostGIS.")
    if stage.status == "confirmed":
        raise HTTPException(409, "Этот импорт уже подтверждён.")

    detector_code = str(payload["detector_code"]).strip()
    site_code = str(payload["site_code"]).strip()
    site_name = str(payload["site_name"]).strip()
    if not site_code or not site_name:
        raise HTTPException(422, "Объект и его код должны быть заполнены.")
    timezone_name = str(payload.get("timezone", "Asia/Qyzylorda"))
    try:
        ZoneInfo(timezone_name)
    except Exception as exc:
        raise HTTPException(422, "Неизвестный часовой пояс.") from exc

    previews = preview_stage(
        db,
        stage,
        staging_root,
        detector_code=detector_code,
        sector_name=payload.get("sector_name"),
    )
    if any(item.parse_errors for item in previews):
        raise HTTPException(422, "В предпросмотре есть ошибки; импорт не подтверждён.")

    detector_id = db.execute(
        text("SELECT id FROM detector_system WHERE code = :code AND is_active"),
        {"code": detector_code},
    ).scalar_one_or_none()
    if detector_id is None:
        raise HTTPException(422, "Выбранный детектор не найден.")

    try:
        site_id = _one(
            db,
            "INSERT INTO survey_site (code, name) VALUES (:code, :name) "
            "ON CONFLICT (code) DO UPDATE SET code = EXCLUDED.code RETURNING id",
            {"code": site_code, "name": site_name},
        )
        common = {
            "detector_code": detector_code,
            "survey_mode": payload["survey_mode"],
            "coordinate_mode": payload["coordinate_mode"],
            "measurement_date": str(payload.get("measurement_date") or ""),
            "timezone": timezone_name,
        }
        job_id = _one(
            db,
            "INSERT INTO import_job "
            "(site_id, imported_by, source_root, mode, common_parameters, status, confirmed_at) "
            "VALUES (:site, :actor, :root, :mode, CAST(:common AS jsonb), 'processing', now()) "
            "RETURNING id",
            {
                "site": site_id,
                "actor": actor_user_id,
                "root": stage.root_name,
                "mode": stage.mode,
                "common": _json(common),
            },
        )
        sector_overrides = payload.get("sector_overrides") or {}
        imported_measurements = imported_calibrations = imported_logs = imported_excluded = 0
        batch_ids: list[str] = []
        for preview in previews:
            source_key = preview.source_key or preview.source_folder.name
            sector_name = str(sector_overrides.get(source_key) or preview.proposed_sector).strip()
            sector_id = _one(
                db,
                "INSERT INTO sector (site_id, name, normalized_name) "
                "VALUES (:site, :name, :normalized) "
                "ON CONFLICT (site_id, normalized_name) DO UPDATE SET name = EXCLUDED.name "
                "RETURNING id",
                {"site": site_id, "name": sector_name, "normalized": _normalized_sector(sector_name)},
            )
            batch_id = _one(
                db,
                "INSERT INTO import_batch "
                "(import_job_id, sector_id, detector_id, source_folder_name, survey_mode, "
                "coordinate_mode, measurement_date, campaign_or_shift, operator_comment, status) "
                "VALUES (:job, :sector, :detector, :folder, :survey, :coordinate, :date, "
                ":campaign, :comment, 'processing') RETURNING id",
                {
                    "job": job_id,
                    "sector": sector_id,
                    "detector": str(detector_id),
                    "folder": source_key,
                    "survey": payload["survey_mode"],
                    "coordinate": payload["coordinate_mode"],
                    "date": payload.get("measurement_date"),
                    "campaign": payload.get("campaign_or_shift"),
                    "comment": payload.get("operator_comment"),
                },
            )
            batch_ids.append(batch_id)
            measurements = [item for item in preview.files if item.role == FileRole.MEASUREMENT]
            calibrations = [item for item in preview.files if item.role == FileRole.CALIBRATION]
            for ordinal, group in enumerate(_measurement_groups(measurements), start=1):
                run_id = _one(
                    db,
                    "INSERT INTO measurement_run "
                    "(batch_id, ordinal, started_at, ended_at, boundary_reason) "
                    "VALUES (:batch, :ordinal, :start, :end, :reason) RETURNING id",
                    {
                        "batch": batch_id,
                        "ordinal": ordinal,
                        "start": _aware(group[0].acquired_at, timezone_name),
                        "end": _aware(group[-1].acquired_at, timezone_name),
                        "reason": "start_or_gap_over_60s",
                    },
                )
                for sequence, record in enumerate(group, start=1):
                    relative = record.path.relative_to(preview.source_folder).as_posix()
                    _insert_record(db, batch_id, run_id, sequence, record, relative, timezone_name)
                    imported_measurements += 1
            for record in calibrations:
                relative = record.path.relative_to(preview.source_folder).as_posix()
                _insert_record(db, batch_id, None, None, record, relative, timezone_name)
                imported_calibrations += 1

            parsed_paths = {item.path.resolve() for item in preview.files}
            excluded_by_path = {item.path.resolve(): item for item in preview.excluded_files}
            for path in preview.source_folder.rglob("*"):
                if not path.is_file() or path.resolve() in parsed_paths:
                    continue
                parts = {part.casefold() for part in path.relative_to(preview.source_folder).parts[:-1]}
                role = "log" if "log" in parts else "unsupported"
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                raw_id = _insert_raw_file(
                    db,
                    batch_id,
                    path.relative_to(preview.source_folder).as_posix(),
                    path,
                    role,
                    None,
                    digest,
                )
                excluded = excluded_by_path.get(path.resolve())
                if excluded is not None:
                    _insert_qc(
                        db,
                        raw_id,
                        "SPECTRUM_EXCLUDED",
                        {
                            "exclusion_code": excluded.code,
                            "reason": excluded.reason,
                            "expected_role": excluded.expected_role.value,
                        },
                    )
                    imported_excluded += 1
                if role == "log":
                    imported_logs += 1
            if preview.excluded_files:
                exclusions = [
                    {
                        "relative_path": item.path.relative_to(preview.source_folder).as_posix(),
                        "code": item.code,
                        "reason": item.reason,
                        "expected_role": item.expected_role.value,
                    }
                    for item in preview.excluded_files[:100]
                ]
                db.execute(
                    text(
                        "INSERT INTO qc_event "
                        "(entity_type, entity_id, code, severity, details) "
                        "VALUES ('import_batch', :batch, 'FILES_EXCLUDED_FROM_ANALYSIS', "
                        "'warning', CAST(:details AS jsonb))"
                    ),
                    {
                        "batch": batch_id,
                        "details": _json(
                            {
                                "count": len(preview.excluded_files),
                                "files": exclusions,
                                "details_truncated": len(preview.excluded_files) > len(exclusions),
                            }
                        ),
                    },
                )
            db.execute(
                text("UPDATE import_batch SET status = 'completed' WHERE id = :id"),
                {"id": batch_id},
            )

        db.execute(text("UPDATE import_job SET status = 'completed' WHERE id = :id"), {"id": job_id})
        db.execute(
            text(
                "INSERT INTO audit_event "
                "(actor_user_id, action, entity_type, entity_id, after_data, ip, user_agent) "
                "VALUES (:actor, 'import.confirm', 'import_job', :job, CAST(:data AS jsonb), "
                "CAST(:ip AS inet), :agent)"
            ),
            {
                "actor": actor_user_id,
                "job": job_id,
                "data": _json({"batch_ids": batch_ids, **common}),
                "ip": ip,
                "agent": user_agent,
            },
        )
        stage.status = "confirmed"
        stage.confirmed_at = utcnow()
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return {
        "import_job_id": job_id,
        "batch_ids": batch_ids,
        "measurement_files": imported_measurements,
        "calibration_files": imported_calibrations,
        "log_files": imported_logs,
        "excluded_files": imported_excluded,
        "status": "completed",
    }
