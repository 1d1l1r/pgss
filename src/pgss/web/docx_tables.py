"""Bounded DOCX table extraction, with no Word/Office runtime or link loading."""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree as ET

from fastapi import HTTPException

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_UNPACKED_BYTES = 40_000_000


class _NoDoctype(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("DTD is not supported")


def read_docx_tables(content: bytes, filename: str):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(item.file_size for item in entries) > MAX_UNPACKED_BYTES:
                raise ValueError("DOCX слишком большой после распаковки")
            xml = archive.read("word/document.xml")
        root = ET.fromstring(xml, parser=ET.XMLParser(target=_NoDoctype()))
        if root.tag != W + "document":
            raise ValueError("Не документ Word")
        body = root.find(W + "body")
        if body is None:
            raise ValueError("Нет содержимого документа")
        tables = list(body.iter(W + "tbl"))
        if not tables or len(tables) > 20:
            raise ValueError("Нужно от 1 до 20 таблиц")
        result, count = [], 0
        for index, table in enumerate(tables, 1):
            # Merged/nested cells cannot be silently shifted into adjacent columns.
            if table.find(".//" + W + "tbl") is not None:
                raise ValueError("Вложенные таблицы не поддерживаются")
            records = []
            for row in table.findall(W + "tr"):
                cells = row.findall(W + "tc")
                count += 1
                if count > 10100 or len(cells) > 100:
                    raise ValueError("Слишком много строк или столбцов")
                values = []
                for cell in cells:
                    span = cell.find(f"{W}tcPr/{W}gridSpan")
                    if cell.find(f"{W}tcPr/{W}vMerge") is not None or (
                        span is not None and span.get(W + "val") != "1"
                    ):
                        raise ValueError("Объединённые ячейки не поддерживаются")
                    paragraphs = [
                        "".join(
                            part.text or "" if part.tag == W + "t" else "\n"
                            for part in p.iter()
                            if part.tag in {W + "t", W + "tab", W + "br", W + "cr"}
                        )
                        for p in cell.findall(W + "p")
                    ]
                    values.append("\n".join(paragraphs).strip())
                records.append(values)
            result.append((f"Таблица {index}", records))
        return result
    except Exception as exc:
        raise HTTPException(
            422,
            f"Не удалось прочитать {filename}: нужен DOCX с обычными таблицами без объединённых ячеек (до 10000 строк).",
        ) from exc
