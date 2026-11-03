from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pgss.web.app import create_app
from pgss.web.config import Settings


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.messages: list[tuple[str, str]] = []
        settings = Settings(
            database_url="sqlite+pysqlite:///:memory:",
            secret="test-secret-that-is-longer-than-32-characters",
            origin="http://testserver",
            secure_cookie=False,
            smtp_host="unused",
        )
        self.mail_patch = patch(
            "pgss.web.auth.send_mail",
            side_effect=lambda _settings, email, code: self.messages.append((email, code)),
        )
        self.mail_patch.start()
        self.client_context = TestClient(create_app(settings, create_schema=True))
        self.client = self.client_context.__enter__()
        self.origin = {"origin": "http://testserver"}

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.mail_patch.stop()

    def test_passwordless_login_is_one_time_and_csrf_protected(self) -> None:
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        response = self.client.post(
            "/api/auth/request", json={"username": "lab.test"}, headers=self.origin
        )
        self.assertEqual(response.status_code, 200, response.text)
        email, code = self.messages[-1]
        self.assertEqual(email, "lab.test@nnc.kz")

        response = self.client.post(
            "/api/auth/verify",
            json={"username": "lab.test", "code": code},
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 200, response.text)
        identity = response.json()
        self.assertEqual(identity["role"], "viewer")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

        reused = self.client.post(
            "/api/auth/verify",
            json={"username": "lab.test", "code": code},
            headers=self.origin,
        )
        self.assertEqual(reused.status_code, 400)
        self.assertEqual(
            self.client.post("/api/auth/logout", headers=self.origin).status_code,
            403,
        )
        logout = self.client.post(
            "/api/auth/logout",
            headers={**self.origin, "X-CSRF-Token": identity["csrf"]},
        )
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_rejects_full_or_external_email(self) -> None:
        for username in ("person@gmail.com", "person@nnc.kz", "person..name"):
            with self.subTest(username=username):
                response = self.client.post(
                    "/api/auth/request", json={"username": username}, headers=self.origin
                )
                self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
