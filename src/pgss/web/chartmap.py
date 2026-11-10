"""Validated, provenance-preserving input for the borehole depth chart utility."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pgss.web.models import AppUser, ChartMapProject, utcnow

MAX_ROWS = 10000


class DepthInput(BaseModel):
    mode: Literal["named", "column", "table"] = "named"
    text: str = Field(default="", max_length=2_000_000)
    site: str = Field(default="", max_length=150)
    well: str = Field(default="", max_length=150)
    start: float = Field(default=0, ge=0, le=1e6, allow_inf_nan=False)
    step: float = Field(default=5, gt=0, le=1e6, allow_inf_nan=False)


class DepthRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site: str = Field(max_length=150)
    well: str = Field(min_length=1, max_length=150)
    depth: float = Field(ge=0, le=1e6, allow_inf_nan=False)
    values: dict[str, float | None] = Field(min_length=1, max_length=30)
    source: str = Field(default="Вставка", max_length=255)
    line: int = Field(ge=1)


class ProjectInput(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    rows: list[DepthRow] = Field(min_length=1, max_length=MAX_ROWS)
    settings: dict = Field(default_factory=dict)
    input_text: str = Field(default="", max_length=2_000_000)
    source_notes: list[str] = Field(default_factory=list, max_length=200)
    revision: int = Field(default=0, ge=0)
    source_import_id: UUID | None = None


def number(value) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError("Ожидается число")
    result = float(str(value).strip().replace("\u00a0", "").replace("−", "-").replace(",", "."))
    if not math.isfinite(result) or abs(result) > 1e15:
        raise ValueError("Нужно конечное число в допустимом диапазоне")
    return result


def row(site, well, depth, values, source, line):
    depth = number(depth)
    if not 0 <= depth <= 1e6 or not str(well).strip():
        raise ValueError("Нужны название скважины и глубина от 0 до 1000000 см")
    return DepthRow(
        site=str(site).strip(),
        well=str(well).strip(),
        depth=depth,
        values=values,
        source=source,
        line=line,
    ).model_dump()


def result(rows, errors, notes=()):
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"Максимум {MAX_ROWS} измерений в проекте.")
    metrics = list(dict.fromkeys(key for item in rows for key in item["values"]))
    return {"rows": rows, "errors": errors, "notes": list(notes), "metrics": metrics}


def parse_text(data: DepthInput):
    rows, errors = [], []
    index = 0
    for line_no, text in enumerate(data.text.lstrip("\ufeff").splitlines(), 1):
        if line_no > MAX_ROWS + 100:
            raise HTTPException(422, "Слишком много строк во вставке.")
        text = text.strip()
        if text.startswith("#"):
            continue
        if not text:
            if data.mode == "column":
                index += 1
            continue
        try:
            if data.mode == "named":
                pieces = (
                    re.split(r"[;\t]", text) if re.search(r"[;\t]", text) else text.rsplit(None, 1)
                )
                identifier, value = [x.strip() for x in pieces]
                site, well, depth = identifier.rsplit("_", 2)
            elif data.mode == "column":
                site, well, depth, value = (
                    data.site,
                    data.well,
                    data.start + index * data.step,
                    text,
                )
                # A broken row still occupies its depth; subsequent values never shift upward.
                index += 1
            else:
                delimiter = "\t" if "\t" in text else ";" if ";" in text else ","
                fields = next(csv.reader([text], delimiter=delimiter))
                if fields[0].strip().casefold() in {"объект", "site", "object"}:
                    continue
                site, well, depth, value = fields
            rows.append(row(site, well, depth, {"Значение": number(value)}, "Вставка", line_no))
        except (ValueError, TypeError) as exc:
            errors.append({"line": line_no, "source": "Вставка", "message": str(exc)[:250]})
    return result(rows, errors)


def metric_name(value: str) -> str | None:
    normalized = re.sub(r"[\s_]+", "", value).casefold()
    if normalized.startswith("cps") or normalized in {
        "общийcps",
        "активность",
        "значение",
        "value",
    }:
        return value.strip()
    return None


def read_excel_tables(content: bytes, filename: str):
    """Read cached values only; never execute formulas, macros or external links."""
    notes = []
    sheets = []
    try:
        if content.startswith(b"\xd0\xcf\x11\xe0"):
            import xlrd

            log = io.StringIO()
            book = xlrd.open_workbook(file_contents=content, on_demand=True, logfile=log)
            try:
                if book.nsheets > 20:
                    raise ValueError("Слишком много листов")
                for sheet in book.sheets():
                    if sheet.nrows > MAX_ROWS + 100 or sheet.ncols > 100:
                        raise ValueError("Лист слишком большой (10000 строк, 100 столбцов)")
                    sheets.append((sheet.name, [sheet.row_values(i) for i in range(sheet.nrows)]))
            finally:
                book.release_resources()
            if log.getvalue():
                notes.append(
                    f"{filename}: Excel прочитан с предупреждением о структуре старого XLS."
                )
        else:
            from openpyxl import load_workbook

            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 40_000_000:
                    raise ValueError("Распакованный Excel превышает 40 МБ")
            book = load_workbook(
                io.BytesIO(content), read_only=True, data_only=True, keep_links=False
            )
            try:
                if len(book.worksheets) > 20:
                    raise ValueError("Слишком много листов")
                for sheet in book.worksheets:
                    if (sheet.max_column or 0) > 100 or (sheet.max_row or 0) > MAX_ROWS + 100:
                        raise ValueError("Лист слишком большой")
                    records = []
                    for cells in sheet.iter_rows(values_only=True):
                        if len(records) > MAX_ROWS + 100 or len(cells) > 100:
                            raise ValueError("Лист слишком большой (10000 строк, 100 столбцов)")
                        records.append(cells)
                    sheets.append((sheet.title, records))
            finally:
                book.close()
    except Exception as exc:
        # Readers expose several format-specific exceptions. Keep paths/internal traces private.
        raise HTTPException(
            422, f"Не удалось прочитать {filename}: проверьте формат XLS/XLSX."
        ) from exc
    return sheets, notes


def parse_excel(content: bytes, filename: str):
    sheets, notes = read_excel_tables(content, filename)
    errors, rows = [], []
    stem = Path(filename).stem
    site, _, well = stem.rpartition("_")
    if not well:
        well, site = stem, ""
    for sheet_name, records in sheets:
        header, identifier, depth_col, metrics = None, None, None, []
        for i, cells in enumerate(records[:30]):
            names = [str(c or "").strip() for c in cells]
            candidates = [
                (j, metric_name(name)) for j, name in enumerate(names) if metric_name(name)
            ]
            if not candidates:
                continue
            normalized = [re.sub(r"[\s_]+", "", n).casefold() for n in names]
            identifier = next(
                (j for j, n in enumerate(normalized) if n in {"имяфайла", "filename", "имя"}), None
            )
            depth_col = next(
                (
                    j
                    for j, n in enumerate(normalized)
                    if n in {"глубина", "глубинасм", "depth", "depthcm"}
                ),
                None,
            )
            if identifier is not None or depth_col is not None:
                header, metrics = i, candidates
                break
        if header is None:
            continue
        for i, cells in enumerate(records[header + 1 :], header + 2):
            if not any(value not in (None, "") for value in cells):
                continue
            source = f"{filename} / {sheet_name}"
            try:
                label = str(cells[identifier]) if identifier is not None else ""
                if depth_col is not None:
                    depth = number(cells[depth_col])
                    item_site, item_well = site, well
                else:
                    match = re.fullmatch(
                        r"\s*(\d+(?:[.,]\d+)?)\s*(?:см|cm)?\s*", label, re.IGNORECASE
                    )
                    if match:
                        depth, item_site, item_well = number(match[1]), site, well
                    else:
                        clean = re.sub(r"\.(?:chn|csv)$", "", label, flags=re.IGNORECASE)
                        item_site, item_well, depth = clean.rsplit("_", 2)
                values = {}
                for j, name in metrics:
                    try:
                        values[name] = number(cells[j])
                    except (ValueError, TypeError, IndexError):
                        values[name] = None
                        errors.append(
                            {
                                "line": i,
                                "source": source,
                                "message": f"{name}: нет числового значения; оставлен пропуск",
                            }
                        )
                rows.append(row(item_site, item_well, depth, values, source[:255], i))
            except (ValueError, TypeError, IndexError) as exc:
                errors.append({"line": i, "source": source, "message": str(exc)[:250]})
    if not rows:
        raise HTTPException(
            422, "Нет таблицы с глубиной/именем файла и столбцами CPS. MDA не используется как CPS."
        )
    notes.append(
        "Excel: значения импортированы как записаны; прежние подстановки CPS=MDA не отменяются автоматически."
    )
    return result(rows, errors, notes)


def parse_docx(content: bytes, filename: str):
    from pgss.web.docx_tables import read_docx_tables

    stem = Path(filename).stem
    suffix = re.search(r"_(Am|Cs|Eu|U)(?:-?(?:241|137|152|238))?$", stem, re.IGNORECASE)
    metric = "CPS_" + suffix[1].capitalize() if suffix else "Значение"
    identifier_stem = stem[: suffix.start()] if suffix else stem
    default_site, _, default_well = identifier_stem.rpartition("_")
    default_well = default_well or identifier_stem
    rows, errors, notes = [], [], []
    for table_name, records in read_docx_tables(content, filename):
        source = f"{filename} / {table_name}"[:255]
        for line, cells in enumerate(records, 1):
            if not any(cells):
                continue
            try:
                if len(cells) != 2:
                    raise ValueError("В таблице нужны два столбца: имя/глубина и значение")
                label, value = cells
                normalized = re.sub(r"[\s_,]+", "", label).casefold()
                if normalized in {
                    "имяфайла",
                    "имя",
                    "filename",
                    "глубина",
                    "глубинасм",
                    "depth",
                    "depthcm",
                }:
                    if re.sub(r"[\s_]+", "", value).casefold().startswith("mda"):
                        raise HTTPException(
                            422, "В DOCX указан столбец MDA; он не используется как CPS."
                        )
                    if metric_name(value) is not None:
                        continue
                label = re.sub(r"\.(?:chn|csv)$", "", label.strip(), flags=re.IGNORECASE)
                if re.fullmatch(r"\d+(?:[.,]\d+)?\s*(?:см|cm)?", label, re.IGNORECASE):
                    depth = re.sub(r"\s*(?:см|cm)$", "", label, flags=re.IGNORECASE)
                    site, well = default_site, default_well
                else:
                    site, well, depth = label.rsplit("_", 2)
                values = {metric: None}
                item = row(site, well, depth, values, source, line)
                try:
                    item["values"][metric] = number(value)
                except (ValueError, TypeError):
                    errors.append(
                        {
                            "line": line,
                            "source": source,
                            "message": f"{metric}: нет числового значения; оставлен пропуск",
                        }
                    )
                rows.append(item)
            except (ValueError, TypeError) as exc:
                errors.append({"line": line, "source": source, "message": str(exc)[:250]})
    if not rows:
        raise HTTPException(422, "В DOCX нет строк вида «объект_скважина_глубина | значение».")
    notes.append(
        f"DOCX: показатель «{metric}» взят из имени файла; проверьте его перед сохранением."
        if suffix
        else "DOCX: показатель не указан в имени файла. Задайте его перед сохранением."
    )
    data = result(rows, errors, notes)
    sites, wells = {r["site"] for r in rows}, {r["well"] for r in rows}
    data["file_metadata"] = {
        "site": next(iter(sites)) if len(sites) == 1 else None,
        "well": next(iter(wells)) if len(wells) == 1 else None,
        "metric": metric,
    }
    return data


def parse_file(content: bytes, filename: str):
    return (
        parse_docx(content, filename)
        if Path(filename).suffix.casefold() == ".docx"
        else parse_excel(content, filename)
    )


def validate_rows(rows):
    for item in rows:
        if any(
            not key.strip()
            or len(key) > 100
            or (value is not None and (not math.isfinite(value) or abs(value) > 1e15))
            for key, value in item.values.items()
        ):
            raise HTTPException(422, "Некорректный показатель или значение.")


def project_payload(db, item):
    actor = db.get(AppUser, item.updated_by)
    return {
        "id": item.id,
        "title": item.title,
        "revision": item.revision,
        "updated_at": item.updated_at.isoformat(),
        "author": actor.email if actor else None,
        "document": item.document,
    }


def save_project(
    db: Session, body, actor: str, project_id: UUID | None = None, *, model=ChartMapProject
):
    validate_rows(body.rows)
    from pgss.web.gk_imports import validate_project_source
    from pgss.web.models import RosePlotProject

    validate_project_source(
        db, body.source_import_id, "roseplot" if model is RosePlotProject else "chartmap", body.rows
    )
    if not body.title.strip():
        raise HTTPException(422, "Укажите название проекта.")
    try:
        encoded_settings = json.dumps(body.settings, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Некорректные настройки проекта.") from exc
    if len(encoded_settings) > 100_000:
        raise HTTPException(422, "Слишком много настроек.")
    item = (
        db.scalar(select(model).where(model.id == str(project_id)).with_for_update())
        if project_id
        else None
    )
    if project_id and item is None:
        raise HTTPException(404, "Проект не найден.")
    if body.revision != (item.revision if item else 0):
        raise HTTPException(409, "Проект уже изменён. Откройте свежую версию или сохраните копию.")
    document = body.model_dump(mode="json", exclude={"title", "revision"})
    if item:
        item.title, item.document, item.revision = body.title.strip(), document, item.revision + 1
        item.updated_by, item.updated_at = actor, utcnow()
    else:
        item = model(
            title=body.title.strip(),
            document=document,
            revision=1,
            created_by=actor,
            updated_by=actor,
        )
        db.add(item)
    db.commit()
    return project_payload(db, item)


def list_projects(db: Session, page: int, size: int, *, model=ChartMapProject):
    total = db.scalar(select(func.count()).select_from(model))
    records = db.scalars(
        select(model)
        .order_by(model.updated_at.desc(), model.id)
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return {
        "total": total,
        "items": [
            {k: v for k, v in project_payload(db, item).items() if k != "document"}
            for item in records
        ],
    }
