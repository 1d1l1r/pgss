from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class FileRole(StrEnum):
    MEASUREMENT = "measurement"
    CALIBRATION = "calibration"
    LOG = "log"
    UNSUPPORTED = "unsupported"


class SpectrumFormat(StrEnum):
    FIELD_CSV = "field_csv"
    LEGACY_CHN_CSV = "legacy_chn_csv"
    ORTEC_CHN = "ortec_chn"


@dataclass(frozen=True, slots=True)
class CalibrationCoefficients:
    zero_kev: float = 0.0
    slope_kev_per_channel: float = 0.0
    quadratic_kev_per_channel2: float = 0.0

    def energy(self, channel: float) -> float:
        return (
            self.zero_kev
            + self.slope_kev_per_channel * channel
            + self.quadratic_kev_per_channel2 * channel * channel
        )


@dataclass(frozen=True, slots=True)
class Location:
    latitude: float
    longitude: float
    elevation_m: float | None = None
    raw_latitude: str | None = None
    raw_longitude: str | None = None


@dataclass(frozen=True, slots=True)
class FilenameClaims:
    raw_name: str
    sector: str | None = None
    responsible: str | None = None
    shift_period: str | None = None
    detector: str | None = None
    acquired_at: datetime | None = None
    is_calibration: bool = False


@dataclass(slots=True)
class SpectrumRecord:
    path: Path
    role: FileRole
    format: SpectrumFormat
    counts: tuple[int, ...]
    live_time_s: float
    real_time_s: float | None
    acquired_at: datetime | None
    reported_calibration: CalibrationCoefficients
    location: Location | None
    sha256: str
    filename_claims: FilenameClaims
    total_counts_reported: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    qc_flags: list[str] = field(default_factory=list)

    @property
    def total_counts(self) -> int:
        return sum(self.counts)


@dataclass(frozen=True, slots=True)
class ExcludedFile:
    path: Path
    expected_role: FileRole
    code: str
    reason: str


@dataclass(slots=True)
class SectorPreview:
    source_folder: Path
    proposed_sector: str
    detector_id: str | None
    source_key: str | None = None
    measurement_files: int = 0
    calibration_files: int = 0
    log_files: int = 0
    unsupported_files: int = 0
    excluded_files: list[ExcludedFile] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    time_start: datetime | None = None
    time_end: datetime | None = None
    files: list[SpectrumRecord] = field(default_factory=list, repr=False)

    @property
    def status(self) -> str:
        if self.parse_errors or self.measurement_files == 0:
            return "error"
        if self.warnings or self.excluded_files:
            return "warning"
        return "ready"
