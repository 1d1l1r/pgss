from __future__ import annotations

import re
from pathlib import Path

from pgss.domain import ExcludedFile, FileRole, SectorPreview
from pgss.ingest.parsers import SpectrumParseError, parse_spectrum


SUPPORTED_SUFFIXES = {".csv", ".chn"}
IGNORED_DIRECTORY_NAMES = {"log"}


def canonical_detector_code(value: str) -> str:
    """Normalize known field aliases without pretending that a claim is authoritative."""

    normalized = re.sub(r"[\s_]", "-", value.strip()).upper()
    match = re.fullmatch(r"(?:LABR|ORTEC)-?(\d+)", normalized)
    return f"ORTEC-{int(match.group(1))}" if match else normalized


def expected_role(path: Path) -> FileRole:
    parents = {part.casefold() for part in path.parts[:-1]}
    if "cal" in parents or path.stem.casefold().startswith("cal_"):
        return FileRole.CALIBRATION
    if "log" in parents:
        return FileRole.LOG
    return FileRole.MEASUREMENT


def exclude(preview: SectorPreview, path: Path, code: str, reason: str) -> None:
    preview.excluded_files.append(
        ExcludedFile(path=path, expected_role=expected_role(path), code=code, reason=reason)
    )


def parse_failure_reason(path: Path, error: Exception) -> str:
    message = str(error)
    if message.startswith("Unknown CSV spectrum layout"):
        return "Формат CSV не распознан"
    if message.startswith("Invalid field CSV metadata"):
        return "Некорректные метаданные полевого CSV"
    if message.startswith("Invalid reported calibration coefficient"):
        return "Некорректный заявленный коэффициент калибровки"
    return message.replace(str(path), path.name)


def preview_single_sector(
    folder: str | Path,
    *,
    sector_name: str | None = None,
    detector_id: str | None = None,
) -> SectorPreview:
    folder = Path(folder)
    preview = SectorPreview(
        source_folder=folder,
        proposed_sector=sector_name or folder.name,
        detector_id=detector_id,
        source_key=folder.name,
    )
    if not folder.is_dir():
        preview.parse_errors.append(f"Folder does not exist: {folder}")
        return preview

    parsed_times = []
    seen_hashes: dict[str, Path] = {}
    for path in sorted((item for item in folder.rglob("*") if item.is_file()), key=lambda p: str(p).casefold()):
        relative_parts = [part.casefold() for part in path.relative_to(folder).parts[:-1]]
        if "log" in relative_parts:
            preview.log_files += 1
            continue
        if path.suffix.casefold() not in SUPPORTED_SUFFIXES:
            preview.unsupported_files += 1
            continue
        try:
            record = parse_spectrum(path)
        except (OSError, SpectrumParseError, ValueError) as exc:
            exclude(preview, path, "SPECTRUM_PARSE_FAILED", parse_failure_reason(path, exc))
            continue

        if len(record.counts) != 1024:
            exclude(
                preview,
                path,
                "INVALID_CHANNEL_COUNT",
                f"Ожидалось 1024 канала, получено {len(record.counts)}",
            )
            continue
        if record.live_time_s <= 0:
            exclude(
                preview,
                path,
                "NON_POSITIVE_LIVE_TIME",
                "Время набора должно быть больше нуля",
            )
            continue
        if record.total_counts <= 0:
            exclude(preview, path, "ZERO_TOTAL_COUNTS", "Все каналы спектра равны нулю")
            continue

        duplicate = seen_hashes.get(record.sha256)
        if duplicate is not None:
            preview.warnings.append(f"Duplicate content: {path.name} = {duplicate.name}")
            record.qc_flags.append("DUPLICATE_RAW_FILE")
        else:
            seen_hashes[record.sha256] = path

        if record.role == FileRole.CALIBRATION:
            preview.calibration_files += 1
        else:
            preview.measurement_files += 1
        preview.files.append(record)
        if record.acquired_at is not None:
            parsed_times.append(record.acquired_at)

        claimed_detector = record.filename_claims.detector
        if (
            detector_id
            and claimed_detector
            and canonical_detector_code(claimed_detector) != canonical_detector_code(detector_id)
        ):
            record.qc_flags.append("FILENAME_DETECTOR_CONFLICT")

    if parsed_times:
        preview.time_start = min(parsed_times)
        preview.time_end = max(parsed_times)
    if preview.measurement_files == 0:
        preview.parse_errors.append("No usable measurement spectra found")
    return preview


def preview_multi_sector(
    root: str | Path,
    *,
    detector_id: str | None = None,
) -> list[SectorPreview]:
    root = Path(root)
    if not root.is_dir():
        return [
            SectorPreview(
                source_folder=root,
                proposed_sector=root.name,
                detector_id=detector_id,
                parse_errors=[f"Folder does not exist: {root}"],
            )
        ]
    sector_folders: list[Path] = []

    def discover_sector_folders(parent: Path) -> None:
        children = sorted(
            (
                item
                for item in parent.iterdir()
                if item.is_dir() and item.name.casefold() not in {"cal", "log"}
            ),
            key=lambda path: path.name.casefold(),
        )
        for folder in children:
            has_direct_measurements = any(
                item.is_file()
                and item.suffix.casefold() in SUPPORTED_SUFFIXES
                and expected_role(item) == FileRole.MEASUREMENT
                for item in folder.iterdir()
            )
            if has_direct_measurements:
                sector_folders.append(folder)
                continue
            discover_sector_folders(folder)

    discover_sector_folders(root)

    if not sector_folders:
        return [
            SectorPreview(
                source_folder=root,
                proposed_sector=root.name,
                detector_id=detector_id,
                source_key=".",
                parse_errors=["No sector folders with measurement spectra found"],
            )
        ]

    previews: list[SectorPreview] = []
    for folder in sorted(
        sector_folders,
        key=lambda path: path.relative_to(root).as_posix().casefold(),
    ):
        preview = preview_single_sector(
            folder,
            sector_name=folder.name,
            detector_id=detector_id,
        )
        preview.source_key = folder.relative_to(root).as_posix()
        previews.append(preview)
    return previews
