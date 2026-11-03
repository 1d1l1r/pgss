from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pgss.web.app import create_app
from pgss.web.config import Settings
from pgss.web.legends import builtin_legends, get_legends, save_legend, validate_levels
from pgss.web.models import AppUser, Base


class LegendTests(unittest.TestCase):
    def test_defaults_reproduce_all_seven_lvl_files(self):
        presets = builtin_legends()
        self.assertEqual(len(presets), 7)
        self.assertEqual(
            [level["value"] for level in presets["surfer-cps"]["levels"]],
            [0, 150, 160, 170, 180, 200, 230, 260, 300, 500, 700, 1000],
        )
        self.assertEqual(
            [level["value"] for level in presets["surfer-cs"]["levels"]],
            [0, 2, 5, 10, 20, 30, 40, 50, 100, 200, 400, 800],
        )
        self.assertEqual(
            presets["surfer-cs"]["levels"][8], {"value": 100, "color": "#990000", "opacity": 0.6}
        )
        self.assertEqual(presets["surfer-am-300000"]["levels"][-1]["value"], 300000)
        self.assertEqual(presets["surfer-am-1500"]["levels"][-1]["color"], "#990099")

    def test_save_new_and_edit_builtin_persists_with_conflict_detection(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = AppUser(email="test@nnc.kz")
            db.add(user)
            db.commit()
            levels = [{"value": -2, "color": "#000000"}, {"value": 3, "color": "#ffffff"}]
            result = save_legend(
                db,
                preset_id=None,
                name="Моя шкала",
                layer="Cs-137",
                levels=levels,
                make_default=True,
                revision=0,
                actor_id=user.id,
            )
            key = result["saved_id"]
            self.assertEqual(get_legends(db)["defaults"]["Cs-137"], key)
            self.assertEqual(len(result["presets"]), 8)
            with self.assertRaises(HTTPException) as error:
                save_legend(
                    db,
                    preset_id=key,
                    name="Старая версия",
                    layer="Cs-137",
                    levels=levels,
                    make_default=False,
                    revision=0,
                    actor_id=user.id,
                )
            self.assertEqual(error.exception.status_code, 409)
            updated = save_legend(
                db,
                preset_id="surfer-cps",
                name="CPS изменён",
                layer="total",
                levels=levels,
                make_default=True,
                revision=1,
                actor_id=user.id,
            )
            self.assertEqual(updated["revision"], 2)
            self.assertEqual(
                next(p for p in updated["presets"] if p["id"] == "surfer-cps")["levels"][0][
                    "value"
                ],
                -2,
            )
        engine.dispose()

    def test_rejects_invalid_or_unordered_levels(self):
        for levels in (
            [{"value": 0, "color": "#000000"}],
            [{"value": 2, "color": "#000000"}, {"value": 1, "color": "#ffffff"}],
            [{"value": 0, "color": "red"}, {"value": 1, "color": "#ffffff"}],
            [{"value": float("nan"), "color": "#000000"}, {"value": 1, "color": "#ffffff"}],
        ):
            with self.assertRaises(HTTPException):
                validate_levels(levels)

    def test_api_auth_csrf_and_readonly_role(self):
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
            self.assertEqual(client.get("/api/settings/map-legends").status_code, 401)
            origin = {"origin": "http://testserver"}

            def login(username):
                client.post("/api/auth/request", json={"username": username}, headers=origin)
                code = mail.call_args.args[2]
                return client.post(
                    "/api/auth/verify", json={"username": username, "code": code}, headers=origin
                ).json()

            identity = login("viewer")
            self.assertEqual(len(client.get("/api/settings/map-legends").json()["presets"]), 7)
            body = {
                "name": "Новая",
                "layer": "total",
                "levels": [{"value": 0, "color": "#000000"}, {"value": 1, "color": "#ffffff"}],
                "revision": 0,
            }
            self.assertEqual(
                client.post(
                    "/api/settings/map-legends",
                    json=body,
                    headers={**origin, "X-CSRF-Token": identity["csrf"]},
                ).status_code,
                403,
            )
            identity = login("admin")
            self.assertEqual(
                client.post("/api/settings/map-legends", json=body, headers=origin).status_code, 403
            )
            response = client.post(
                "/api/settings/map-legends",
                json=body,
                headers={**origin, "X-CSRF-Token": identity["csrf"]},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["revision"], 1)


if __name__ == "__main__":
    unittest.main()
