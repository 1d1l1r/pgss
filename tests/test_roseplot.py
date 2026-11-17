import io
from unittest.mock import patch

import pytest
import xlsxwriter
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pgss.web.app import create_app
from pgss.web.config import Settings
from pgss.web.roseplot import AngularInput, extract_angle, parse_excel, parse_text


def excel_bytes():
    stream = io.BytesIO()
    with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
        sheet = book.add_worksheet("Основные_данные")
        sheet.write_row(0, 0, ["N", "Имя_файла", "Общий CPS", "CPS_Am_60", "MDA_Am_60"])
        sheet.write_row(1, 0, [1, "1267_2_10 см_0 гр.csv", 10, 2, 20])
        sheet.write_row(2, 0, [2, "1267_2_10 см_45,5 гр", 0, None, 20])
        sheet.write_row(3, 0, [3, "1267_2_10 см_360°", -1, 1, 20])
        sheet.write_row(4, 0, [4, "Сломанное имя", 10, 1, 20])
    return stream.getvalue()


def test_names_text_and_excel_preserve_raw_values():
    assert extract_angle("1267_2_10 см_45,5 гр.csv") == ("1267_2_10 см", 45.5)
    assert extract_angle("0 гр", "Well") == ("Well", 0)
    with pytest.raises(ValueError):
        extract_angle("G_361 гр")
    text = parse_text(AngularInput(text="Группа;Угол;CPS\nG;0;0\nG;360;-1,5\nG;-1;2"))
    assert [r["angle"] for r in text["rows"]] == [0, 360]
    assert text["rows"][1]["values"]["CPS"] == -1.5
    assert len(text["errors"]) == 1
    report = parse_excel(excel_bytes(), "measurement.xlsx")
    assert len(report["rows"]) == 3
    assert report["metrics"] == ["Общий CPS", "CPS_Am_60"]
    assert report["rows"][1]["values"]["CPS_Am_60"] is None
    assert report["rows"][2]["angle"] == 360
    assert report["rows"][2]["values"]["Общий CPS"] == -1
    assert report["rows"][0]["source"] == "measurement.xlsx / Основные_данные"
    assert len(report["errors"]) == 2


def test_explicit_angle_column_and_group():
    stream = io.BytesIO()
    with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
        sheet = book.add_worksheet()
        sheet.write_row(0, 0, ["Группа", "Угол", "CPS"])
        sheet.write_row(1, 0, ["Well_10 см", 90, 0.02])
        sheet.write_row(2, 0, ["", 180, 3])
    data = parse_excel(stream.getvalue(), "report.xlsx")
    assert data["rows"][0]["group"] == "Well_10 см"
    assert data["rows"][0]["angle"] == 90
    assert len(data["rows"]) == 1
    assert len(data["errors"]) == 1


@pytest.mark.parametrize("header", ["legacy", "Имя_файла"])
def test_numeric_measurement_names_use_file_group_and_preserve_angles(header):
    stream = io.BytesIO()
    with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
        sheet = book.add_worksheet("_")
        sheet.write_row(
            0,
            0,
            [
                "N",
                "_" if header == "legacy" else header,
                "_",
                "",
                "",
                "Y",
                "X",
                " CPS",
                "MDA_Am_60",
                "CPS_Am_60",
                "MDA_Cs_662",
                "CPS_Cs_662",
                "MDA_Eu_152_344",
                "CPS_Eu_152_344",
            ],
        )
        for i, angle in enumerate(
            [0, "135", "180", "225", "270", "315", "45", "90", "45,5", "360"], 1
        ):
            sheet.write_row(
                i,
                0,
                [
                    i,
                    angle,
                    "10/27/2026 5:02:20 PM",
                    "",
                    "",
                    "",
                    "",
                    118.5,
                    0.88,
                    0.88,
                    0.43,
                    0.44,
                    0.67,
                    0.99,
                ],
            )
        sheet.write_row(11, 0, [11, "361", "", "", "", "", "", 5, 0.1, 0, 0.1, -1, 0.1, None])
        sheet.write_row(12, 0, [12, "Сломанное имя", "", "", "", "", "", 5])
        book.add_worksheet("C_").write_row(0, 0, [" ", "_"])
    filename = "SAnalayzer_ОПП Могильник М-3_угловой_11 - 205 см.xlsx"
    data = parse_excel(stream.getvalue(), filename)
    assert [row["angle"] for row in data["rows"]] == [0, 135, 180, 225, 270, 315, 45, 90, 360]
    assert {row["group"] for row in data["rows"]} == {filename[:-5]}
    assert data["metrics"] == ["CPS", "CPS_Am_60", "CPS_Cs_662", "CPS_Eu_152_344"]
    assert data["rows"][0]["values"] == {
        "CPS": 118.5,
        "CPS_Am_60": 0.88,
        "CPS_Cs_662": 0.44,
        "CPS_Eu_152_344": 0.99,
    }
    assert data["rows"][1]["name"] == "135"
    assert data["rows"][1]["source"] == f"{filename} / _"
    assert data["rows"][1]["line"] == 3
    assert [error["line"] for error in data["errors"]] == [10, 12, 13]
    assert "целый угол" in data["errors"][0]["message"]
    assert any("числовые имена" in note for note in data["notes"])


def test_plain_angles_require_group_and_unlabelled_numbers_are_not_guessed():
    assert extract_angle("45,5", "Well") == ("Well", 45.5)
    for name, fallback in [("45", ""), ("361", "Well"), ("-1", "Well"), ("nan", "Well")]:
        with pytest.raises(ValueError):
            extract_angle(name, fallback)
    stream = io.BytesIO()
    with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
        sheet = book.add_worksheet()
        sheet.write_row(0, 0, ["N", "Показание", "_", "CPS"])
        sheet.write_row(1, 0, [1, 45, 90, 120])
    with pytest.raises(HTTPException, match="Нет измерений"):
        parse_excel(stream.getvalue(), "ambiguous.xlsx")


def test_api_permissions_projects_isolated_from_depth_and_revision_conflict():
    settings = Settings(
        database_url="sqlite:///:memory:",
        secret="long-test-secret-with-32-plus-characters",
        origin="http://testserver",
        secure_cookie=False,
        bootstrap_admins="admin@nnc.kz",
    )
    with (
        patch("pgss.web.auth.send_mail") as mail,
        TestClient(create_app(settings, create_schema=True)) as client,
    ):
        assert client.get("/api/roseplot/projects").status_code == 401
        origin = {"origin": "http://testserver"}

        def login(username):
            client.post("/api/auth/request", json={"username": username}, headers=origin)
            code = mail.call_args.args[2]
            me = client.post(
                "/api/auth/verify", json={"username": username, "code": code}, headers=origin
            ).json()
            return {**origin, "X-CSRF-Token": me["csrf"]}

        headers = login("viewer")
        imported = client.post(
            "/api/roseplot/files", files={"file": ("angles.xlsx", excel_bytes())}, headers=headers
        )
        assert imported.status_code == 200, imported.text
        body = {
            "title": "ГК по углам",
            "rows": imported.json()["rows"],
            "settings": {"duplicates": "mean"},
            "revision": 0,
        }
        assert client.post("/api/roseplot/projects", json=body, headers=headers).status_code == 403
        headers = login("admin")
        assert client.post("/api/roseplot/projects", json=body, headers=origin).status_code == 403
        saved = client.post("/api/roseplot/projects", json=body, headers=headers)
        assert saved.status_code == 200, saved.text
        project = saved.json()
        assert client.get("/api/roseplot/projects").json()["total"] == 1
        assert client.get("/api/chartmap/projects").json()["total"] == 0
        assert (
            client.get("/api/roseplot/projects/" + project["id"]).json()["document"]["rows"]
            == body["rows"]
        )
        assert client.get("/api/chartmap/projects/" + project["id"]).status_code == 404
        body["revision"] = 1
        endpoint = "/api/roseplot/projects/" + project["id"]
        assert client.put(endpoint, json=body, headers=headers).json()["revision"] == 2
        assert client.put(endpoint, json=body, headers=headers).status_code == 409
        body["rows"][0]["angle"] = 361
        assert client.put(endpoint, json=body, headers=headers).status_code == 422
        assert client.get("/api/roseplot/projects?page=0").status_code == 422
