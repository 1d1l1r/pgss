from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pgss.domain import FilenameClaims


def parse_filename_claims(path: str | Path) -> FilenameClaims:
    """Parse claims from the right side of a filename without trusting them.

    Expected legacy grammar:
    Sector_Responsible_ShiftPeriod_Detector_DDMMYYYYhhmmss.ext
    Sector itself may contain underscores, so parsing is intentionally right-biased.
    """

    name = Path(path).name
    stem = Path(name).stem
    is_calibration = stem.casefold().startswith("cal_")
    if is_calibration:
        stem = stem[4:]

    parts = stem.split("_")
    acquired_at = None
    if parts:
        try:
            acquired_at = datetime.strptime(parts[-1], "%d%m%Y%H%M%S")
        except ValueError:
            pass

    if len(parts) < 5 or acquired_at is None:
        return FilenameClaims(
            raw_name=name,
            acquired_at=acquired_at,
            is_calibration=is_calibration,
        )

    return FilenameClaims(
        raw_name=name,
        sector="_".join(parts[:-4]) or None,
        responsible=parts[-4] or None,
        shift_period=parts[-3] or None,
        detector=parts[-2] or None,
        acquired_at=acquired_at,
        is_calibration=is_calibration,
    )
