"""Run a synthetic CHN calibration and field CSV measurement without a database."""

from __future__ import annotations

import argparse
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.special import ndtr

from pgss.analysis import (
    CS137_ENERGY_KEV,
    NativeSpectrumInput,
    fit_cs137_calibration,
    fit_cs137_poisson_window,
)
from pgss.domain import CalibrationCoefficients
from pgss.ingest import parse_spectrum

LIVE_SECONDS = 30
GAIN = 2.3
FWHM_KEV = 14.0
SIGNAL_CPS = 18.0
CAL_FILE = "Cal/Cal_demo_01012000120000.Chn"
FIELD_FILE = "demo_01012000120100.csv"


def generate(folder: Path) -> None:
    """Create two synthetic spectra in a new directory. Never replace survey data."""
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "Cal").mkdir()
    rng = np.random.default_rng(1729)
    edges = (np.arange(1025) - 0.5) * GAIN
    sigma = FWHM_KEV / 2.354820045
    peak = np.diff(ndtr((edges - CS137_ENERGY_KEV) / sigma))

    def counts(rate: float) -> np.ndarray:
        return rng.poisson(LIVE_SECONDS * (0.16 * GAIN + rate * peak))

    # ORTEC integer header with live and real times in 20 ms ticks.
    ticks = LIVE_SECONDS * 50
    header = struct.pack(
        "<hHH2sII8s4sHH", -1, 1, 1, b"00", ticks, ticks, b"01Jan00", b"1200", 0, 1024
    )
    (folder / CAL_FILE).write_bytes(header + counts(600).astype("<i4").tobytes())
    field = counts(SIGNAL_CPS)
    rows = [*map(str, field), "", f"{LIVE_SECONDS};{field.sum()};{GAIN}", "", "0,0N;0,0E;0"]
    (folder / FIELD_FILE).write_bytes(("\n".join(rows) + "\n").encode("ascii"))


def run(folder: Path) -> None:
    generate(folder)
    reference = parse_spectrum(folder / CAL_FILE)
    field = parse_spectrum(folder / FIELD_FILE)
    fit = fit_cs137_calibration(reference.counts)
    gain = fit.slope_kev_per_channel_zero_fixed
    calibration = CalibrationCoefficients(slope_kev_per_channel=gain)
    result = fit_cs137_poisson_window(
        [NativeSpectrumInput(field.counts, field.live_time_s, calibration)],
        fwhm_kev=fit.fwhm_channel * gain,
    )
    print(f"Synthetic Cs-137 | {len(field.counts)} channels | {field.live_time_s:g} s live time")
    print(f"Fitted gain       {gain:.4f} keV/channel")
    print(f"Simulated signal  {SIGNAL_CPS:.2f} CPS")
    print(f"Estimated signal  {result.estimated_cps:.2f} CPS")
    print(f"Std. uncertainty  {result.standard_uncertainty_cps:.2f} CPS")
    print(f"Detected          {result.detected}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, help="Keep the inputs in a new directory")
    args = parser.parse_args()
    if args.save is not None:
        run(args.save)
    else:
        with TemporaryDirectory() as tmp:
            run(Path(tmp) / "sector")
