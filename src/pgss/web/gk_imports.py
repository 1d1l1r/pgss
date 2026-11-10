"""Immutable GK source files and parsed datasets, separate from chart projects."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import defer

from pgss.web import chartmap, roseplot
from pgss.web.models import AppUser, GKImportBatch, GKRawFile

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BATCH_BYTES = 100 * 1024 * 1024
PARSER_VERSION = "gk-import-1.1"


class FileOverride(BaseModel):
    site: str | None = Field(default=None, max_length=150)
    well: str | None = Field(default=None, min_length=1, max_length=150)
    prefix: str = Field(default="", max_length=100)
    metric: str | None = Field(default=None, min_length=1, max_length=100)


class ImportInput(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    site_name: str = Field(min_length=1, max_length=150)
    measurement_date: date | None = None
    comment: str = Field(default="", max_length=2000)
    overrides: list[FileOverride] = Field(default_factory=list, max_length=100)
    manual_input: dict | None = None


def _parse(kind, content, filename, manual_input=None):
    parser = chartmap if kind == "chartmap" else roseplot
    if manual_input is not None:
        payload = (
            chartmap.DepthInput if kind == "chartmap" else roseplot.AngularInput
        ).model_validate(manual_input)
        return parser.parse_text(payload)
    try:
        return (chartmap.parse_file if kind == "chartmap" else parser.parse_excel)(
            content, filename
        )
    except HTTPException as exc:
        return {
            "rows": [],
            "errors": [{"line": 0, "source": filename, "message": str(exc.detail)[:1000]}],
            "notes": [],
            "metrics": [],
        }


def store_import(db, kind, actor_id, metadata: ImportInput, files):
    if not metadata.title.strip() or not metadata.site_name.strip():
        raise HTTPException(422, "Укажите название набора и объект съёмки.")
    if len(files) > 100 or files and metadata.manual_input is not None:
        raise HTTPException(422, "Выберите до 100 файлов или одну ручную вставку.")
    if not files and metadata.manual_input is None:
        raise HTTPException(422, "Для импорта нужны исходные файлы или ручная вставка.")
    if metadata.overrides and len(metadata.overrides) != len(files):
        raise HTTPException(422, "Паспорт файлов не соответствует выбранным файлам.")
    batch = GKImportBatch(
        kind=kind,
        title=metadata.title.strip(),
        site_name=metadata.site_name.strip(),
        measurement_date=metadata.measurement_date,
        comment=metadata.comment.strip(),
        created_by=actor_id,
        document={},
    )
    db.add(batch)
    db.flush()
    sources = []
    total_bytes = 0
    for i, file in enumerate(files):
        content = file.file.read(MAX_FILE_BYTES + 1)
        total_bytes += len(content)
        if len(content) > MAX_FILE_BYTES or total_bytes > MAX_BATCH_BYTES:
            raise HTTPException(413, "Лимит импорта: 10 МиБ на файл и 100 МиБ на набор.")
        filename = re.sub(
            r"[\x00-\x1f\x7f]", "_", Path((file.filename or "data.xlsx").replace("\\", "/")).name
        )[:200]
        override = metadata.overrides[i] if metadata.overrides else FileOverride()
        sources.append((filename, content, override))
    if metadata.manual_input is not None:
        model = (
            chartmap.DepthInput if kind == "chartmap" else roseplot.AngularInput
        ).model_validate(metadata.manual_input)
        metadata.manual_input = model.model_dump()
        sources.append(("Вставка.txt", model.text.encode("utf-8"), FileOverride()))
    rows, notes = [], []
    for i, (filename, content, override) in enumerate(sources):
        parsed = _parse(kind, content, filename, metadata.manual_input)
        parsed["error_count"] = len(parsed["errors"])
        parsed["errors"] = parsed["errors"][:1000]
        notes.extend(parsed["notes"])
        notes.extend(
            f"{filename}:{error['line']}: {error['message']}" for error in parsed["errors"][:100]
        )
        if parsed["error_count"] > 100:
            notes.append(
                f"{filename}: замечаний {parsed['error_count']}, подробности — в паспорте файла."
            )
        for original in parsed["rows"]:
            row = dict(original)
            if kind == "chartmap":
                if override.site is not None:
                    row["site"] = override.site.strip()
                if override.well is not None:
                    row["well"] = override.well.strip()
                if override.metric is not None:
                    if not override.metric.strip() or len(row["values"]) != 1:
                        raise HTTPException(
                            422, "Переименование показателя доступно для файла с одним показателем."
                        )
                    row["values"] = {override.metric.strip(): next(iter(row["values"].values()))}
                chartmap.DepthRow.model_validate(row)
            else:
                if override.prefix.strip():
                    row["group"] = override.prefix.strip() + " · " + row["group"]
                roseplot.AngularRow.model_validate(row)
            rows.append(row)
        if len(rows) > chartmap.MAX_ROWS:
            raise HTTPException(422, "В наборе максимум 10000 измерений. Разделите импорт.")
        db.add(
            GKRawFile(
                batch_id=batch.id,
                ordinal=i,
                filename=filename,
                content=content,
                sha256=hashlib.sha256(content).digest(),
                byte_size=len(content),
                parser_version=PARSER_VERSION,
                parsed_data=parsed,
                metadata_overrides=override.model_dump(),
            )
        )
    batch.document = {
        "rows": rows,
        "source_notes": list(dict.fromkeys(notes))[:200],
        "manual_input": metadata.manual_input,
    }
    db.commit()
    return get_import(db, kind, batch.id)


def _batch(db, kind, batch_id):
    item = db.get(GKImportBatch, str(batch_id))
    if item is None or item.kind != kind:
        raise HTTPException(404, "Набор импортированных данных не найден.")
    return item


def _metadata(db, item):
    actor = db.get(AppUser, item.created_by)
    return {
        "id": item.id,
        "kind": item.kind,
        "title": item.title,
        "site_name": item.site_name,
        "measurement_date": item.measurement_date.isoformat() if item.measurement_date else None,
        "comment": item.comment,
        "created_at": item.created_at.isoformat(),
        "author": actor.email if actor else None,
    }


def get_import(db, kind, batch_id):
    item = _batch(db, kind, batch_id)
    files = db.scalars(
        select(GKRawFile)
        .options(defer(GKRawFile.content))
        .where(GKRawFile.batch_id == item.id)
        .order_by(GKRawFile.ordinal)
    ).all()
    return {
        **_metadata(db, item),
        "document": item.document,
        "files": [
            {
                "id": file.id,
                "filename": file.filename,
                "sha256": file.sha256.hex(),
                "byte_size": file.byte_size,
                "parser_version": file.parser_version,
                "row_count": len(file.parsed_data["rows"]),
                "excluded": not bool(file.parsed_data["rows"]),
                "error_count": file.parsed_data.get("error_count", len(file.parsed_data["errors"])),
                "errors": file.parsed_data["errors"],
                "overrides": file.metadata_overrides,
            }
            for file in files
        ],
    }


def get_file(db, kind, batch_id, file_id):
    _batch(db, kind, batch_id)
    item = db.get(GKRawFile, str(file_id))
    if item is None or item.batch_id != str(batch_id):
        raise HTTPException(404, "Исходный файл не найден.")
    return item


def _year():
    return extract(
        "year", func.coalesce(GKImportBatch.measurement_date, func.date(GKImportBatch.created_at))
    )


def list_imports(db, kind, page, size, search="", year=None, site=""):
    query = select(GKImportBatch).where(GKImportBatch.kind == kind)
    if search.strip():
        query = query.where(
            or_(
                GKImportBatch.title.contains(search.strip(), autoescape=True),
                GKImportBatch.site_name.contains(search.strip(), autoescape=True),
            )
        )
    if year is not None:
        query = query.where(_year() == year)
    if site:
        query = query.where(GKImportBatch.site_name == site)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    # Do not load source bytes or whole row arrays while browsing the library.
    items = (
        db.execute(
            query.with_only_columns(
                GKImportBatch.id,
                GKImportBatch.title,
                GKImportBatch.site_name,
                GKImportBatch.measurement_date,
                GKImportBatch.created_at,
                func.json_array_length(GKImportBatch.document["rows"]).label("row_count"),
            )
            .order_by(GKImportBatch.created_at.desc(), GKImportBatch.id)
            .offset((page - 1) * size)
            .limit(size)
        )
        .mappings()
        .all()
    )
    return {"total": total, "items": [dict(item) for item in items]}


def import_options(db, kind):
    years = db.scalars(
        select(_year()).where(GKImportBatch.kind == kind).distinct().order_by(_year().desc())
    ).all()
    sites = db.scalars(
        select(GKImportBatch.site_name)
        .where(GKImportBatch.kind == kind)
        .distinct()
        .order_by(GKImportBatch.site_name)
    ).all()
    return {"years": [int(year) for year in years], "sites": sites}


def validate_project_source(db, source_id: UUID | None, kind, rows):
    if source_id is None:
        return
    item = _batch(db, kind, source_id)
    if [row.model_dump() for row in rows] != item.document["rows"]:
        raise HTTPException(
            422,
            "Исходные данные импорта неизменяемы. Для проекта можно менять настройки отображения и выбор точек.",
        )
