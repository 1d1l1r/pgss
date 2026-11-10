import io
import zipfile
from unittest.mock import patch
from xml.sax.saxutils import escape

import pytest
from fastapi import HTTPException

from pgss.web.chartmap import parse_file
from pgss.web.docx_tables import W


def docx(records=None, *, xml=None):
    if xml is None:
        rows = "".join(
            "<w:tr>"
            + "".join(
                f"<w:tc><w:p><w:r><w:t>{escape(str(cell))}</w:t></w:r></w:p></w:tc>"
                for cell in cells
            )
            + "</w:tr>"
            for cells in records
        )
        xml = f'<w:document xmlns:w="{W[1:-1]}"><w:body><w:tbl>{rows}</w:tbl></w:body></w:document>'
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return output.getvalue()


def test_named_table_suffix_names_gaps_and_provenance():
    content = docx(
        [
            ["1003_1_0", "0"],
            ["1003_1_10", "−2,5"],
            ["1003_1_20", ""],
            ["1003_1_30", "nan"],
            ["broken", "7"],
            ["1003_1_50", "18.8"],
        ]
    )
    data = parse_file(content, "wrong_names_Am.DOCX")
    assert [r["depth"] for r in data["rows"]] == [0, 10, 20, 30, 50]
    assert [r["values"]["CPS_Am"] for r in data["rows"]] == [0, -2.5, None, None, 18.8]
    assert data["file_metadata"] == {"site": "1003", "well": "1", "metric": "CPS_Am"}
    assert data["rows"][0]["source"] == "wrong_names_Am.DOCX / Таблица 1"
    assert data["rows"][-1]["line"] == 6
    assert len(data["errors"]) == 3


def test_header_numeric_depth_and_unknown_metric():
    data = parse_file(
        docx([["Глубина, см", "CPS"], ["0 см", "8.01"], ["10", "2,94"]]),
        "101_3_Cs.docx",
    )
    assert [r["depth"] for r in data["rows"]] == [0, 10]
    assert data["file_metadata"] == {"site": "101", "well": "3", "metric": "CPS_Cs"}
    assert not data["errors"]
    generic = parse_file(docx([["S_1_0", "7"]]), "measurement.docx")
    assert generic["metrics"] == ["Значение"]
    with pytest.raises(HTTPException) as exc:
        parse_file(docx([["Имя файла", "MDA_Cs"], ["S_1_0", "99"]]), "S_1_Cs.docx")
    assert exc.value.status_code == 422


def test_multiple_wells_keep_cell_identifiers():
    data = parse_file(docx([["S_1_0", "1"], ["Other_2_0", "2"]]), "misleading_9_Am.docx")
    assert [(r["site"], r["well"]) for r in data["rows"]] == [("S", "1"), ("Other", "2")]
    assert data["file_metadata"]["site"] is None and data["file_metadata"]["well"] is None


@pytest.mark.parametrize(
    "content",
    [
        b"broken docx",
        docx(
            xml='<!DOCTYPE w:document [<!ENTITY data "123">]><w:document xmlns:w="'
            + W[1:-1]
            + '"><w:body>&data;</w:body></w:document>'
        ),
        docx(
            xml='<w:document xmlns:w="'
            + W[1:-1]
            + '"><w:body><w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p/></w:tc></w:tr></w:tbl></w:body></w:document>'
        ),
        docx(
            xml='<w:document xmlns:w="'
            + W[1:-1]
            + '"><w:body><w:tbl><w:tr><w:tc><w:tbl/></w:tc></w:tr></w:tbl></w:body></w:document>'
        ),
    ],
)
def test_bad_or_ambiguous_docx_is_rejected(content):
    with pytest.raises(HTTPException) as exc:
        parse_file(content, "test.docx")
    assert exc.value.status_code == 422


def test_split_word_runs_are_read_as_one_value():
    xml = (
        '<w:document xmlns:w="'
        + W[1:-1]
        + '"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>S_1_0</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>12</w:t></w:r><w:r><w:t>,34</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'
    )
    assert parse_file(docx(xml=xml), "S_1_Am.docx")["rows"][0]["values"] == {"CPS_Am": 12.34}
    broken = xml.replace("<w:r><w:t>,34", "<w:r><w:br/><w:t>,34")
    data = parse_file(docx(xml=broken), "S_1_Am.docx")
    assert data["rows"][0]["values"] == {"CPS_Am": None}, (
        "do not concatenate separate lines into a number"
    )
    assert len(data["errors"]) == 1


def test_unpacked_size_is_bounded():
    with patch("pgss.web.docx_tables.MAX_UNPACKED_BYTES", 10), pytest.raises(HTTPException):
        parse_file(docx([["S_1_0", "7"]]), "test.docx")
