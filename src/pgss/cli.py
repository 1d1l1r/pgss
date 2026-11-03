from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from pgss.analysis import fit_cs137_calibration
from pgss.domain import FileRole, SectorPreview, SpectrumRecord
from pgss.ingest import parse_spectrum, preview_multi_sector, preview_single_sector


def _json_value(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, tuple) and len(value) > 64:
        return {"length": len(value), "sum": sum(value)}
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _record_summary(record: SpectrumRecord) -> dict[str, Any]:
    result = asdict(record)
    result["counts"] = {"length": len(record.counts), "sum": record.total_counts}
    return _json_value(result)


def _preview_summary(preview: SectorPreview) -> dict[str, Any]:
    return {
        "source_folder": str(preview.source_folder),
        "source_key": preview.source_key,
        "proposed_sector": preview.proposed_sector,
        "detector_id": preview.detector_id,
        "measurement_files": preview.measurement_files,
        "calibration_files": preview.calibration_files,
        "log_files": preview.log_files,
        "unsupported_files": preview.unsupported_files,
        "excluded_files": [
            {
                "path": str(item.path),
                "expected_role": item.expected_role.value,
                "code": item.code,
                "reason": item.reason,
            }
            for item in preview.excluded_files
        ],
        "time_start": preview.time_start.isoformat() if preview.time_start else None,
        "time_end": preview.time_end.isoformat() if preview.time_end else None,
        "warnings": preview.warnings,
        "parse_errors": preview.parse_errors,
        "status": preview.status,
        "qc_counts": _qc_counts(preview),
    }


def _qc_counts(preview: SectorPreview) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in preview.files:
        for flag in record.qc_flags:
            counts[flag] = counts.get(flag, 0) + 1
    return counts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pgss")
    sub = parser.add_subparsers(dest="command", required=True)

    parse_cmd = sub.add_parser("parse", help="Parse one CSV/CHN spectrum")
    parse_cmd.add_argument("path")
    parse_cmd.add_argument("--fit-cs137", action="store_true")

    single = sub.add_parser("preview-single", help="Preview one sector folder")
    single.add_argument("folder")
    single.add_argument("--sector")
    single.add_argument("--detector")

    multi = sub.add_parser("preview-multi", help="Preview immediate child folders as sectors")
    multi.add_argument("root")
    multi.add_argument("--detector")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "parse":
        record = parse_spectrum(args.path)
        payload: dict[str, Any] = _record_summary(record)
        if args.fit_cs137:
            payload["cs137_fit"] = asdict(fit_cs137_calibration(record.counts))
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_value))
        return 0
    if args.command == "preview-single":
        preview = preview_single_sector(
            args.folder,
            sector_name=args.sector,
            detector_id=args.detector,
        )
        print(json.dumps(_preview_summary(preview), ensure_ascii=False, indent=2))
        return 0 if preview.status != "error" else 2
    if args.command == "preview-multi":
        previews = preview_multi_sector(args.root, detector_id=args.detector)
        print(json.dumps([_preview_summary(item) for item in previews], ensure_ascii=False, indent=2))
        return 0 if all(item.status != "error" for item in previews) else 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
