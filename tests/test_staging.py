from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from pgss.web.app import create_app
from pgss.web.config import Settings


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_FILE = (
    ROOT
    / "SAMPLE"
    / "Files"
    / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
)


@unittest.skipUnless(SAMPLE_FILE.is_file(), "Local SAMPLE fixtures are not included in the repository")
class StagingApiTests(unittest.TestCase):
    def test_operator_uploads_browser_folder_and_gets_preview(self) -> None:
        messages: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as staging_root:
            settings = Settings(
                database_url="sqlite+pysqlite:///:memory:",
                secret="test-secret-that-is-longer-than-32-characters",
                origin="http://testserver",
                secure_cookie=False,
                smtp_host="unused",
                staging_root=staging_root,
                bootstrap_admins="importer@nnc.kz",
            )
            with patch(
                "pgss.web.auth.send_mail",
                side_effect=lambda _settings, email, code: messages.append((email, code)),
            ):
                with TestClient(create_app(settings, create_schema=True)) as client:
                    origin = {"origin": "http://testserver"}
                    client.post("/api/auth/request", json={"username": "importer"}, headers=origin)
                    code = messages[-1][1]
                    login = client.post(
                        "/api/auth/verify",
                        json={"username": "importer", "code": code},
                        headers=origin,
                    )
                    self.assertEqual(login.json()["role"], "admin")
                    headers = {**origin, "X-CSRF-Token": login.json()["csrf"]}
                    stage = client.post(
                        "/api/imports/staging",
                        json={"mode": "single_sector", "root_name": "Sector-101"},
                        headers=headers,
                    )
                    self.assertEqual(stage.status_code, 200, stage.text)
                    stage_id = stage.json()["id"]
                    upload = client.post(
                        f"/api/imports/staging/{stage_id}/files",
                        data={"relative_path": f"Sector-101/{SAMPLE_FILE.name}"},
                        files={"file": (SAMPLE_FILE.name, SAMPLE_FILE.read_bytes(), "text/csv")},
                        headers=headers,
                    )
                    self.assertEqual(upload.status_code, 200, upload.text)
                    preview = client.get(
                        f"/api/imports/staging/{stage_id}/preview",
                        params={"detector_code": "ORTEC-12", "sector_name": "101-X10"},
                    )
                    self.assertEqual(preview.status_code, 200, preview.text)
                    result = preview.json()
                    self.assertEqual(result["measurement_files"], 1)
                    self.assertEqual(result["sectors"][0]["proposed_sector"], "101-X10")
                    self.assertEqual(result["sectors"][0]["qc_flags"]["FILENAME_DETECTOR_CONFLICT"], 1)


if __name__ == "__main__":
    unittest.main()
