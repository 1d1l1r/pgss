"""Angular CPS measurements for gamma logging; preserve every source row."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pgss.web.chartmap import MAX_ROWS, number, read_excel_tables, result

ANGLE = re.compile(r"^(.*?)_?(-?\d+(?:[.,]\d+)?)\s*(?:град|гр|г|deg|°)\.?$", re.IGNORECASE)
PLAIN_ANGLE = re.compile(r"^-?\d+(?:[.,]\d+)?$")


class AngularRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group: str = Field(min_length=1, max_length=200)
    angle: float = Field(ge=0, le=360, allow_inf_nan=False)
    name: str = Field(default="", max_length=255)
    values: dict[str, float | None] = Field(min_length=1, max_length=30)
    source: str = Field(default="Вставка", max_length=255)
    line: int = Field(ge=1)


class AngularInput(BaseModel):
    text: str = Field(max_length=2_000_000)


class ProjectInput(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    rows: list[AngularRow] = Field(min_length=1, max_length=MAX_ROWS)
    settings: dict = Field(default_factory=dict)
    input_text: str = Field(default="", max_length=2_000_000)
    source_notes: list[str] = Field(default_factory=list, max_length=200)
    revision: int = Field(default=0, ge=0)
    source_import_id: UUID | None = None


def clean_name(value):
    return re.sub(r"\.(?:csv|chn)$", "", " ".join(str(value).split()), flags=re.IGNORECASE)


def extract_angle(value, fallback=""):
    name = clean_name(value)
    match = ANGLE.fullmatch(name)
    if match:
        group = match[1].rstrip("_ ") or fallback
        angle = number(match[2])
    elif fallback and PLAIN_ANGLE.fullmatch(name):
        group, angle = fallback, number(name)
    else:
        raise ValueError("В имени нет угла: ожидается «Группа_45 гр»")
    if not group or not 0 <= angle <= 360:
        raise ValueError("Нужны название группы и угол от 0 до 360°")
    return group, angle


def angular_row(group, angle, values, source, line, name=""):
    group, angle = str(group).strip(), number(angle)
    if not group or not 0 <= angle <= 360:
        raise ValueError("Нужны название группы и угол от 0 до 360°")
    return AngularRow(
        group=group, angle=angle, values=values, source=source, line=line, name=name
    ).model_dump()


def parse_text(data: AngularInput):
    rows, errors = [], []
    for line_no, text in enumerate(data.text.lstrip("\ufeff").splitlines(), 1):
        if line_no > MAX_ROWS + 100:
            raise HTTPException(422, "Слишком много строк во вставке.")
        if not text.strip() or text.lstrip().startswith("#"):
            continue
        try:
            if "\t" in text or ";" in text:
                cells = next(csv.reader([text], delimiter="\t" if "\t" in text else ";"))
            else:
                cells = text.rsplit(None, 1)
            if line_no == 1 and any(s.strip().casefold() in {"угол", "angle"} for s in cells):
                continue
            if len(cells) == 3:
                group, angle, value = cells
                name = f"{group}_{angle} гр"
            elif len(cells) == 2:
                name, value = cells
                group, angle = extract_angle(name)
            else:
                raise ValueError("Нужны «Группа;Угол;CPS» или «Группа_45 гр Значение»")
            rows.append(angular_row(group, angle, {"CPS": number(value)}, "Вставка", line_no, name))
        except (ValueError, TypeError) as exc:
            errors.append({"line": line_no, "source": "Вставка", "message": str(exc)[:250]})
    return result(rows, errors)


def parse_excel(content: bytes, filename: str):
    sheets, notes = read_excel_tables(content, filename)
    rows, errors = [], []
    for sheet_name, records in sheets:
        for header, cells in enumerate(records[:30]):
            names = [str(c or "").strip() for c in cells]
            metrics = [
                (i, n)
                for i, n in enumerate(names)
                if "cps" in n.casefold() and "mda" not in n.casefold()
            ]
            if not metrics:
                continue
            norm = [re.sub(r"[\s_°,]+", "", n).casefold() for n in names]
            angle_col = next(
                (i for i, n in enumerate(norm) if n in {"угол", "уголград", "angle", "angledeg"}),
                None,
            )
            group_col = next(
                (i for i, n in enumerate(norm) if n in {"группа", "group", "база", "скважина"}),
                None,
            )
            # Legacy names may live in any text column, not only Имя_файла.
            scores = [
                sum(
                    bool(ANGLE.fullmatch(clean_name(record[i])))
                    for record in records[header + 1 : header + 201]
                    if i < len(record)
                )
                for i in range(len(names))
            ]
            identifier = max(range(len(names)), key=lambda i: scores[i])
            has_identifier = bool(scores[identifier])
            if not scores[identifier] and angle_col is None:
                # Some SAnalyzer reports contain only a numeric angle in the
                # name column. Never infer it from arbitrary numeric columns:
                # N, coordinates and CPS can all look like plausible angles.
                named_column = next(
                    (i for i, n in enumerate(norm) if n in {"имяфайла", "filename", "имя", "name"}),
                    None,
                )
                legacy_layout = norm[0] in {"n", "№", "номер"} and names[1:2] == ["_"]
                if named_column is None and legacy_layout:
                    named_column = 1
                if named_column is None or not any(
                    named_column < len(record)
                    and PLAIN_ANGLE.fullmatch(clean_name(record[named_column]))
                    for record in records[header + 1 : header + 201]
                ):
                    continue
                identifier, has_identifier = named_column, True
                notes.append(
                    f"{filename} / {sheet_name}: числовые имена измерений приняты за углы; "
                    "ожидаются целые градусы 0–360, название группы взято из имени Excel-файла."
                )
            notes.append(
                f"{filename} / {sheet_name}: угол из «{names[angle_col] if angle_col is not None else names[identifier]}»."
            )
            for line_no, record in enumerate(records[header + 1 :], header + 2):
                if not any(v not in (None, "") for v in record):
                    continue
                source = f"{filename} / {sheet_name}"[:255]
                try:
                    name = str(record[identifier]) if has_identifier else ""
                    if angle_col is not None:
                        angle = number(record[angle_col])
                        group = (
                            str(record[group_col] or "").strip()
                            if group_col is not None
                            else Path(filename).stem
                        )
                    else:
                        group, angle = extract_angle(name, Path(filename).stem)
                        if PLAIN_ANGLE.fullmatch(clean_name(name)) and not angle.is_integer():
                            raise ValueError(
                                "Числовое имя измерения должно задавать целый угол от 0 до 360°"
                            )
                    values = {}
                    for column, metric in metrics:
                        try:
                            values[metric] = number(record[column])
                        except (ValueError, TypeError, IndexError):
                            values[metric] = None
                            errors.append(
                                {
                                    "line": line_no,
                                    "source": source,
                                    "message": f"{metric}: пропуск числового значения",
                                }
                            )
                    rows.append(angular_row(group, angle, values, source, line_no, name))
                    if len(rows) > MAX_ROWS:
                        raise HTTPException(422, "Максимум 10000 измерений в проекте.")
                except (ValueError, TypeError, IndexError) as exc:
                    errors.append({"line": line_no, "source": source, "message": str(exc)[:250]})
            break
    if not rows:
        raise HTTPException(
            422,
            "Нет измерений с углом и столбцами CPS. Нужен столбец «Угол» или имя вида "
            "«1267_2_10 см_45 гр». Числовые углы также допустимы в столбце имени "
            "или стандартном отчёте SAnalyzer.",
        )
    notes.append(
        "Значения CPS взяты из отчёта без пересчёта активности. Прежние подстановки CPS=MDA не отменяются автоматически."
    )
    return result(rows, errors, notes)
