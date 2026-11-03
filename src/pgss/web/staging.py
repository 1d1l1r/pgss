from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from pgss.ingest.discovery import preview_multi_sector, preview_single_sector
from pgss.web.models import StagedImport, StagedUpload


def _safe_name(value: str) -> str:
    value = value.strip().replace("\\", "/").split("/")[-1]
    if not value or value in {".", ".."} or not re.fullmatch(r"[^\x00-\x1f:]+", value):
        raise HTTPException(422, "Некорректное имя корневой папки.")
    return value


def safe_relative_path(value: str) -> PurePosixPath:
    normalized = value.strip().replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or len(normalized) > 1800
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or any(":" in part or "\x00" in part for part in path.parts)
    ):
        raise HTTPException(422, "Некорректный относительный путь файла.")
    return path


def create_stage(db: Session, owner_user_id: str, mode: str, root_name: str) -> StagedImport:
    if mode not in {"single_sector", "multi_sector"}:
        raise HTTPException(422, "Неизвестный режим импорта.")
    row = StagedImport(
        owner_user_id=owner_user_id,
        mode=mode,
        root_name=_safe_name(root_name),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_stage(db: Session, stage_id: str, user_id: str, *, is_admin: bool = False) -> StagedImport:
    row = db.get(StagedImport, stage_id)
    if row is None or (row.owner_user_id != user_id and not is_admin):
        raise HTTPException(404, "Черновик импорта не найден.")
    return row


def stage_directory(staging_root: str | Path, stage_id: str) -> Path:
    root = Path(staging_root).resolve()
    target = (root / stage_id).resolve()
    if target.parent != root:
        raise HTTPException(400, "Некорректный идентификатор импорта.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def import_root(staging_root: str | Path, stage: StagedImport) -> Path:
    directory = stage_directory(staging_root, stage.id)
    nested = directory / stage.root_name
    return nested if nested.is_dir() else directory


def store_upload(
    db: Session,
    stage: StagedImport,
    staging_root: str | Path,
    relative_path: str,
    stream: BinaryIO,
    max_bytes: int,
) -> StagedUpload:
    if stage.status not in {"uploading", "ready"}:
        raise HTTPException(409, "Этот импорт уже подтверждён.")
    relative = safe_relative_path(relative_path)
    existing = db.scalar(
        select(StagedUpload).where(
            StagedUpload.staged_import_id == stage.id,
            StagedUpload.relative_path == relative.as_posix(),
        )
    )
    if existing is not None:
        return existing

    base = stage_directory(staging_root, stage.id)
    target = base.joinpath(*relative.parts).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(422, "Путь файла выходит за пределы импорта.") from exc
    target.parent.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    size = 0
    fd, temporary_name = tempfile.mkstemp(prefix=".upload-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, "Файл превышает допустимый размер.")
                digest.update(chunk)
                output.write(chunk)
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise

    row = StagedUpload(
        staged_import_id=stage.id,
        relative_path=relative.as_posix(),
        byte_size=size,
        sha256=digest.digest(),
    )
    db.add(row)
    stage.status = "uploading"
    db.commit()
    db.refresh(row)
    return row


def preview_stage(
    db: Session,
    stage: StagedImport,
    staging_root: str | Path,
    *,
    detector_code: str | None = None,
    sector_name: str | None = None,
):
    root = import_root(staging_root, stage)
    if stage.mode == "multi_sector":
        previews = preview_multi_sector(root, detector_id=detector_code)
    else:
        previews = [
            preview_single_sector(
                root,
                sector_name=sector_name or stage.root_name,
                detector_id=detector_code,
            )
        ]
    stage.status = "ready" if all(item.status != "error" for item in previews) else "uploading"
    db.commit()
    return previews


def preview_payload(previews) -> dict[str, object]:
    sectors = []
    total_measurements = total_calibrations = total_logs = total_errors = total_excluded = 0
    for item in previews:
        flag_counts: dict[str, int] = {}
        for record in item.files:
            for flag in record.qc_flags:
                flag_counts[flag] = flag_counts.get(flag, 0) + 1
        sectors.append(
            {
                "folder": item.source_key or item.source_folder.name,
                "proposed_sector": item.proposed_sector,
                "status": item.status,
                "measurement_files": item.measurement_files,
                "calibration_files": item.calibration_files,
                "log_files": item.log_files,
                "unsupported_files": item.unsupported_files,
                "excluded_files": [
                    {
                        "filename": excluded.path.name,
                        "relative_path": excluded.path.relative_to(item.source_folder).as_posix(),
                        "expected_role": excluded.expected_role.value,
                        "code": excluded.code,
                        "reason": excluded.reason,
                    }
                    for excluded in item.excluded_files
                ],
                "time_start": item.time_start,
                "time_end": item.time_end,
                "parse_errors": item.parse_errors,
                "warnings": item.warnings,
                "qc_flags": flag_counts,
            }
        )
        total_measurements += item.measurement_files
        total_calibrations += item.calibration_files
        total_logs += item.log_files
        total_errors += len(item.parse_errors)
        total_excluded += len(item.excluded_files)
    return {
        "status": "error" if total_errors else "warning" if total_excluded else "ready",
        "sector_count": len(sectors),
        "measurement_files": total_measurements,
        "calibration_files": total_calibrations,
        "log_files": total_logs,
        "excluded_files": total_excluded,
        "parse_error_count": total_errors,
        "sectors": sectors,
    }
