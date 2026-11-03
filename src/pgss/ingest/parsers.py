from __future__ import annotations

import csv
import hashlib
import re
import struct
from datetime import datetime
from pathlib import Path

from pgss.domain import (
    CalibrationCoefficients,
    FileRole,
    Location,
    SpectrumFormat,
    SpectrumRecord,
)
from pgss.ingest.filename import parse_filename_claims


class SpectrumParseError(ValueError):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _number(value: str) -> float:
    return float(value.strip().replace(",", "."))


def _read_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1251", errors="replace")


_DDM_RE = re.compile(r"^\s*(\d{1,3})\s*,\s*(\d+(?:[.,]\d+)?)\s*([NSEW])?\s*$", re.I)


def parse_degrees_decimal_minutes(raw: str) -> float:
    match = _DDM_RE.match(raw)
    if not match:
        raise SpectrumParseError(f"Unsupported coordinate: {raw!r}")
    degrees = float(match.group(1))
    minutes = float(match.group(2).replace(",", "."))
    if minutes >= 60:
        raise SpectrumParseError(f"Coordinate minutes out of range: {raw!r}")
    value = degrees + minutes / 60.0
    if (match.group(3) or "").upper() in {"S", "W"}:
        value = -value
    return value


def _role_for_path(path: Path) -> FileRole:
    parent_names = {part.casefold() for part in path.parts[:-1]}
    if "log" in parent_names:
        return FileRole.LOG
    if "cal" in parent_names or path.stem.casefold().startswith("cal_"):
        return FileRole.CALIBRATION
    return FileRole.MEASUREMENT


def parse_spectrum(path: str | Path) -> SpectrumRecord:
    path = Path(path)
    suffix = path.suffix.casefold()
    if suffix == ".chn":
        return parse_chn(path)
    if suffix == ".csv":
        return parse_csv(path)
    raise SpectrumParseError(f"Unsupported extension: {path.suffix}")


def parse_chn(path: str | Path) -> SpectrumRecord:
    """Read the ORTEC integer CHN layout used by the supplied instruments.

    The old Delphi converter indexed channel[i + 1]. This parser reads the binary
    channel array directly from offset 32 and therefore preserves channels 0..1023.
    """

    path = Path(path)
    data = path.read_bytes()
    if len(data) < 32:
        raise SpectrumParseError(f"CHN header is truncated: {path}")

    type_tag, mca, segment = struct.unpack_from("<hHH", data, 0)
    if type_tag != -1:
        raise SpectrumParseError(f"Unexpected CHN type tag {type_tag}: {path}")
    start_seconds = data[6:8].decode("ascii", errors="replace").strip("\x00 ")
    real_ticks, live_ticks = struct.unpack_from("<II", data, 8)
    date_raw = data[16:24].decode("ascii", errors="replace").strip("\x00 ")
    time_raw = data[24:28].decode("ascii", errors="replace").strip("\x00 ")
    channel_offset, channel_count = struct.unpack_from("<HH", data, 28)
    if not 1 <= channel_count <= 65535:
        raise SpectrumParseError(f"Invalid CHN channel count {channel_count}: {path}")

    counts_start = 32
    counts_end = counts_start + channel_count * 4
    if len(data) < counts_end:
        raise SpectrumParseError(f"CHN channel data is truncated: {path}")
    counts = struct.unpack_from(f"<{channel_count}i", data, counts_start)

    calibration = CalibrationCoefficients()
    metadata: dict[str, object] = {
        "mca": mca,
        "segment": segment,
        "channel_offset": channel_offset,
        "chn_start_date": date_raw,
        "chn_start_time": time_raw,
        "chn_start_seconds": start_seconds,
    }
    footer = counts_end
    if len(data) >= footer + 28:
        footer_tag = struct.unpack_from("<h", data, footer)[0]
        if footer_tag == -102:
            zero, slope, quadratic = struct.unpack_from("<fff", data, footer + 4)
            calibration = CalibrationCoefficients(zero, slope, quadratic)
            metadata["peak_calibration"] = struct.unpack_from("<fff", data, footer + 16)
        else:
            metadata["unexpected_footer_tag"] = footer_tag

    acquired_at = _parse_chn_datetime(date_raw, time_raw, start_seconds)
    claims = parse_filename_claims(path)
    if claims.acquired_at is not None:
        acquired_at = claims.acquired_at

    qc_flags: list[str] = []
    if channel_count != 1024:
        qc_flags.append("UNEXPECTED_CHANNEL_COUNT")

    return SpectrumRecord(
        path=path,
        role=_role_for_path(path),
        format=SpectrumFormat.ORTEC_CHN,
        counts=tuple(counts),
        live_time_s=live_ticks * 0.02,
        real_time_s=real_ticks * 0.02,
        acquired_at=acquired_at,
        reported_calibration=calibration,
        location=None,
        sha256=_sha256(data),
        filename_claims=claims,
        metadata=metadata,
        qc_flags=qc_flags,
    )


def _parse_chn_datetime(date_raw: str, time_raw: str, seconds_raw: str) -> datetime | None:
    # ORTEC example: 20Aug26 + 1140 + 42 (DDMonYY, HHMM, SS).
    value = f"{date_raw}{time_raw}{seconds_raw.zfill(2)}"
    try:
        return datetime.strptime(value, "%d%b%y%H%M%S")
    except ValueError:
        return None


def parse_csv(path: str | Path) -> SpectrumRecord:
    path = Path(path)
    data = path.read_bytes()
    text = _read_text(data)
    rows = list(csv.reader(text.splitlines(), delimiter=";"))
    if _looks_like_legacy_chn_csv(rows):
        return _parse_legacy_chn_csv(path, data, rows)
    if _looks_like_field_csv(rows):
        return _parse_field_csv(path, data, rows)
    raise SpectrumParseError(f"Unknown CSV spectrum layout: {path}")


def _looks_like_field_csv(rows: list[list[str]]) -> bool:
    if len(rows) < 1028:
        return False
    try:
        for index in (0, 1, 511, 1023):
            int(rows[index][0].strip())
    except (ValueError, IndexError):
        return False
    return len(rows[1025]) >= 3 and len(rows[1027]) >= 2


def _parse_field_csv(path: Path, data: bytes, rows: list[list[str]]) -> SpectrumRecord:
    counts = tuple(int(rows[index][0].strip()) for index in range(1024))
    try:
        live_time = _number(rows[1025][0])
        total_reported = int(_number(rows[1025][1]))
    except (ValueError, IndexError) as exc:
        raise SpectrumParseError(f"Invalid field CSV metadata: {path}") from exc

    raw_reported_slope = rows[1025][2].strip() if len(rows[1025]) > 2 else ""
    try:
        reported_slope = _number(raw_reported_slope) if raw_reported_slope else 0.0
    except ValueError as exc:
        raise SpectrumParseError(f"Invalid reported calibration coefficient: {path}") from exc

    location = None
    try:
        raw_lat, raw_lon = rows[1027][0].strip(), rows[1027][1].strip()
        elevation = _number(rows[1027][2]) if len(rows[1027]) > 2 and rows[1027][2] else None
        location = Location(
            latitude=parse_degrees_decimal_minutes(raw_lat),
            longitude=parse_degrees_decimal_minutes(raw_lon),
            elevation_m=elevation,
            raw_latitude=raw_lat,
            raw_longitude=raw_lon,
        )
    except (SpectrumParseError, ValueError, IndexError):
        location = None

    claims = parse_filename_claims(path)
    qc_flags: list[str] = []
    if sum(counts) != total_reported:
        qc_flags.append("TOTAL_COUNTS_MISMATCH")
    if not raw_reported_slope:
        qc_flags.append("REPORTED_CALIBRATION_MISSING")
    if location is None:
        qc_flags.append("COORDINATES_MISSING_OR_INVALID")

    return SpectrumRecord(
        path=path,
        role=_role_for_path(path),
        format=SpectrumFormat.FIELD_CSV,
        counts=counts,
        live_time_s=live_time,
        real_time_s=None,
        acquired_at=claims.acquired_at,
        reported_calibration=CalibrationCoefficients(slope_kev_per_channel=reported_slope),
        location=location,
        sha256=_sha256(data),
        filename_claims=claims,
        total_counts_reported=total_reported,
        qc_flags=qc_flags,
    )


def _looks_like_legacy_chn_csv(rows: list[list[str]]) -> bool:
    if len(rows) < 1026:
        return False
    try:
        return rows[0][0].strip() == "0" and rows[1][0].strip() == "1" and rows[1024][0].strip() == "1024"
    except IndexError:
        return False


def _parse_legacy_chn_csv(path: Path, data: bytes, rows: list[list[str]]) -> SpectrumRecord:
    # This layout was produced by the old converter and is retained for audit only.
    # Row 0 has no count; rows 1..1024 contain the shifted data.
    counts = tuple(int(_number(rows[index][2])) for index in range(1, 1025))
    live_time = _number(rows[1025][1])
    real_time = _number(rows[1026][1]) if len(rows) > 1026 and len(rows[1026]) > 1 else None
    slope = _number(rows[1][1]) if len(rows[1]) > 1 else 0.0
    claims = parse_filename_claims(path)
    flags = ["LEGACY_CHN_CONVERTER_CHANNEL_SHIFT"]
    if counts and counts[-1] > max(10000, 100 * max(counts[:-1], default=0)):
        flags.append("LEGACY_CHN_LAST_CHANNEL_CORRUPT")
    return SpectrumRecord(
        path=path,
        role=_role_for_path(path),
        format=SpectrumFormat.LEGACY_CHN_CSV,
        counts=counts,
        live_time_s=live_time,
        real_time_s=real_time,
        acquired_at=claims.acquired_at,
        reported_calibration=CalibrationCoefficients(slope_kev_per_channel=slope),
        location=None,
        sha256=_sha256(data),
        filename_claims=claims,
        qc_flags=flags,
    )
