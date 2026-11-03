from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

import numpy as np

from pgss.domain import CalibrationCoefficients


@dataclass(frozen=True, slots=True)
class WindowInput:
    measurement_id: str
    acquired_at: datetime
    live_time_s: float
    energy_counts: np.ndarray


@dataclass(frozen=True, slots=True)
class RollingSpectrum:
    anchor_measurement_id: str
    support_measurement_ids: tuple[str, ...]
    summed_counts: np.ndarray
    summed_live_time_s: float


def rebin_counts_to_energy(
    counts: Sequence[int] | np.ndarray,
    calibration: CalibrationCoefficients,
    target_energy_edges_kev: Sequence[float] | np.ndarray,
) -> np.ndarray:
    """Conservatively rebin channel counts onto a common energy grid.

    Counts are treated as uniformly distributed inside each source channel. The
    cumulative spectrum is interpolated at target edges and then differenced.
    This avoids peak broadening caused by summing drifting spectra channel-wise.
    """

    source_counts = np.asarray(counts, dtype=float)
    target_edges = np.asarray(target_energy_edges_kev, dtype=float)
    if source_counts.ndim != 1 or source_counts.size == 0:
        raise ValueError("counts must be a non-empty one-dimensional array")
    if target_edges.ndim != 1 or target_edges.size < 2 or np.any(np.diff(target_edges) <= 0):
        raise ValueError("target energy edges must be strictly increasing")

    channel_edges = np.arange(source_counts.size + 1, dtype=float) - 0.5
    source_edges = np.array([calibration.energy(edge) for edge in channel_edges])
    if np.any(np.diff(source_edges) <= 0):
        raise ValueError("calibration must be monotonic over the spectrum")

    cumulative = np.r_[0.0, np.cumsum(source_counts)]
    target_cumulative = np.interp(
        target_edges,
        source_edges,
        cumulative,
        left=0.0,
        right=float(cumulative[-1]),
    )
    rebinned = np.diff(target_cumulative)
    return np.clip(rebinned, 0.0, None)


def centered_rolling_spectra(
    records: Sequence[WindowInput],
    *,
    window_size: int = 5,
    max_adjacent_gap_s: float = 30.0,
) -> list[RollingSpectrum]:
    """Build centered rolling sums without crossing acquisition-time gaps.

    Edge anchors use the available 3/4 spectra. The exact support and summed live
    time are returned, so callers never divide blindly by the nominal window size.
    """

    if window_size < 1 or window_size % 2 == 0:
        raise ValueError("window_size must be a positive odd number")
    if max_adjacent_gap_s <= 0:
        raise ValueError("max_adjacent_gap_s must be positive")
    if not records:
        return []

    segments: list[list[WindowInput]] = []
    current: list[WindowInput] = []
    for record in records:
        if current:
            gap = (record.acquired_at - current[-1].acquired_at).total_seconds()
            if gap < 0:
                raise ValueError("records must be sorted by acquired_at")
            if gap > max_adjacent_gap_s:
                segments.append(current)
                current = []
        current.append(record)
    segments.append(current)

    half = window_size // 2
    output: list[RollingSpectrum] = []
    for segment in segments:
        expected_shape = segment[0].energy_counts.shape
        if any(item.energy_counts.shape != expected_shape for item in segment):
            raise ValueError("all energy-aligned spectra must use the same grid")
        for index, anchor in enumerate(segment):
            start = max(0, index - half)
            end = min(len(segment), index + half + 1)
            support = segment[start:end]
            output.append(
                RollingSpectrum(
                    anchor_measurement_id=anchor.measurement_id,
                    support_measurement_ids=tuple(item.measurement_id for item in support),
                    summed_counts=np.sum([item.energy_counts for item in support], axis=0),
                    summed_live_time_s=sum(item.live_time_s for item in support),
                )
            )
    return output
