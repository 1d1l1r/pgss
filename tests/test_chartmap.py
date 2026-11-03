from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

import xlsxwriter
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pgss.web.app import create_app
from pgss.web.chartmap import DepthInput, parse_excel, parse_text
from pgss.web.config import Settings


class ChartMapTests(unittest.TestCase):
    def test_real_legacy_excel_all_cps_and_provenance(self):
        path = Path("SAMPLE/Source/ChartMap/1267_1B.xls")
        if not path.exists():
            self.skipTest("Optional real legacy XLS is not present")
        result = parse_excel(path.read_bytes(), path.name)
        self.assertEqual(len(result["rows"]), 141)
        self.assertEqual(len(result["metrics"]), 4)
        first = result["rows"][0]
        self.assertEqual((first["site"], first["well"], first["depth"]), ("1267", "1B", 0))
        self.assertEqual(first["values"]["CPS_Am_60"], 58.97)
        self.assertEqual(first["values"]["CPS_Eu_152_344"], 2.6)
        self.assertFalse(any(name.startswith("MDA") for name in first["values"]))
        self.assertEqual(result["rows"][-1]["depth"], 700)
        self.assertIn("1267_1B.xls", first["source"])
        self.assertEqual(result["errors"], [])

    def test_invalid_column_values_and_blanks_do_not_shift_depths(self):
        result = parse_text(
            DepthInput(mode="column", site="S", well="1", text="0\nbad\n\n-3,5", start=10, step=5)
        )
        self.assertEqual([row["depth"] for row in result["rows"]], [10, 25])
        self.assertEqual([row["values"]["Значение"] for row in result["rows"]], [0, -3.5])
        self.assertEqual(result["errors"][0]["line"], 2)
        named = parse_text(DepthInput(text="объект_с_подчёркиванием_1B_5 1,5\nS_1_10 nan"))
        self.assertEqual(named["rows"][0]["site"], "объект_с_подчёркиванием")
        self.assertEqual(len(named["errors"]), 1)
        table = parse_text(
            DepthInput(mode="table", text="Объект\tСкважина\tГлубина\tЗначение\nS\t1\t0\t0")
        )
        self.assertEqual(table["rows"][0]["values"]["Значение"], 0)

    def test_xlsx_missing_metric_is_a_gap_not_zero(self):
        buffer = io.BytesIO()
        with xlsxwriter.Workbook(buffer, {"in_memory": True}) as workbook:
            sheet = workbook.add_worksheet("Data")
            sheet.write_row(0, 0, ["Имя_файла", "CPS_Am_60", "CPS_Cs_662", "MDA_Am_60"])
            sheet.write_row(1, 0, ["0 см", 0, 5, 99])
            sheet.write_row(2, 0, ["5 см", None, -1, 99])
        result = parse_excel(buffer.getvalue(), "S_12.xlsx")
        self.assertEqual(result["rows"][0]["values"]["CPS_Am_60"], 0)
        self.assertIsNone(result["rows"][1]["values"]["CPS_Am_60"])
        self.assertEqual(result["rows"][1]["values"]["CPS_Cs_662"], -1)
        self.assertEqual(len(result["errors"]), 1)
        with self.assertRaises(HTTPException):
            parse_excel(b"invalid", "broken.xlsx")

    def test_api_authenticated_preview_saved_project_and_conflict(self):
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
            origin = {"origin": "http://testserver"}
            self.assertEqual(client.get("/api/chartmap/projects").status_code, 401)
            self.assertEqual(client.get("/api/chartmap/scales").status_code, 401)

            def login(name):
                client.post("/api/auth/request", json={"username": name}, headers=origin)
                code = mail.call_args.args[2]
                me = client.post(
                    "/api/auth/verify", json={"username": name, "code": code}, headers=origin
                ).json()
                return {**origin, "X-CSRF-Token": me["csrf"]}

            headers = login("viewer")
            scale = {
                "name": "Мой градиент",
                "mode": "gradient",
                "levels": [{"value": 0, "color": "#000000"}, {"value": 100, "color": "#ffffff"}],
                "revision": 0,
            }
            self.assertEqual(client.get("/api/chartmap/scales").json()["presets"], [])
            self.assertEqual(
                client.post("/api/chartmap/scales", json=scale, headers=headers).status_code, 403
            )
            parsed = client.post(
                "/api/chartmap/parse", json={"text": "S_1_0 0\nS_1_5 10"}, headers=headers
            )
            self.assertEqual(parsed.status_code, 200)
            body = {
                "title": "Скважины",
                "rows": parsed.json()["rows"],
                "settings": {"metric": "Значение"},
                "revision": 0,
            }
            self.assertEqual(
                client.post("/api/chartmap/projects", json=body, headers=headers).status_code, 403
            )
            headers = login("admin")
            self.assertEqual(
                client.post("/api/chartmap/scales", json=scale, headers=origin).status_code, 403
            )
            response = client.post("/api/chartmap/scales", json=scale, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            custom_id = response.json()["saved_id"]
            self.assertEqual(
                client.get("/api/chartmap/scales").json()["presets"][0]["mode"], "gradient"
            )
            self.assertEqual(
                client.post("/api/chartmap/scales", json=scale, headers=headers).status_code, 409
            )
            # Both libraries share a settings row but never replace one another's presets/defaults.
            maps = client.get("/api/settings/map-legends").json()
            map_scale = {**scale, "layer": "total", "revision": maps["revision"]}
            self.assertEqual(
                client.post(
                    "/api/settings/map-legends", json=map_scale, headers=headers
                ).status_code,
                200,
            )
            library = client.get("/api/chartmap/scales").json()
            scale.update(
                id=custom_id, name="Обновлённая", mode="steps", revision=library["revision"]
            )
            response = client.post("/api/chartmap/scales", json=scale, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(response.json()["presets"]), 1)
            self.assertEqual(response.json()["presets"][0]["name"], "Обновлённая")
            self.assertEqual(response.json()["presets"][0]["mode"], "steps")
            self.assertEqual(len(client.get("/api/settings/map-legends").json()["presets"]), 8)
            scale["revision"] = response.json()["revision"]
            scale["levels"].reverse()
            self.assertEqual(
                client.post("/api/chartmap/scales", json=scale, headers=headers).status_code, 422
            )
            self.assertEqual(
                client.post("/api/chartmap/projects", json=body, headers=origin).status_code, 403
            )
            saved = client.post("/api/chartmap/projects", json=body, headers=headers)
            self.assertEqual(saved.status_code, 200, saved.text)
            project = saved.json()
            self.assertEqual(
                client.get("/api/chartmap/projects/" + project["id"]).json()["document"]["rows"],
                body["rows"],
            )
            body["revision"] = 1
            self.assertEqual(
                client.put(
                    "/api/chartmap/projects/" + project["id"], json=body, headers=headers
                ).json()["revision"],
                2,
            )
            self.assertEqual(
                client.put(
                    "/api/chartmap/projects/" + project["id"], json=body, headers=headers
                ).status_code,
                409,
            )
            self.assertEqual(client.get("/api/chartmap/projects?size=1").json()["total"], 1)
            self.assertEqual(client.get("/api/chartmap/projects?page=0").status_code, 422)


if __name__ == "__main__":
    unittest.main()
