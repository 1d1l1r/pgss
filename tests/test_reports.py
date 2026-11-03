from __future__ import annotations

import io
import smtplib
import unittest
import zipfile
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from pgss.web.app import create_app
from pgss.web.config import Settings
from pgss.web.exporter import ExportArtifact
from pgss.web.models import AppUser, Base, ReportDelivery
from pgss.web.reports import (
    ReportPackage,
    build_report_package,
    deliver_report,
    list_deliveries,
    normalize_recipients,
    save_recipients,
)


class ReportPackageTests(unittest.TestCase):
    def test_batch_contains_one_distinct_file_per_run_even_with_same_sector_name(self):
        run_ids = [str(uuid4()), str(uuid4())]
        artifacts = [
            ExportArtifact(str(uuid4()), "pgss_sector.xlsx", value, "hash", 12)
            for value in (b"first-sector", b"second-sector")
        ]
        with (
            patch("pgss.web.reports._analysis_rows", return_value=({}, [{}])),
            patch("pgss.web.reports.create_xlsx_export", side_effect=artifacts) as export,
        ):
            package = build_report_package(
                None, run_ids=run_ids + [run_ids[0]], actor_user_id="actor", mapping_mode="native"
            )
        self.assertEqual(package.run_ids, run_ids)
        self.assertEqual(export.call_count, 2)
        self.assertEqual(package.media_type, "application/zip")
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertEqual(
                {archive.read(name) for name in archive.namelist()},
                {b"first-sector", b"second-sector"},
            )

    def test_single_run_remains_a_regular_excel(self):
        artifact = ExportArtifact(str(uuid4()), "pgss_sector.xlsx", b"xlsx", "hash", 12)
        with (
            patch("pgss.web.reports._analysis_rows", return_value=({}, [{}])),
            patch("pgss.web.reports.create_xlsx_export", return_value=artifact),
        ):
            package = build_report_package(
                None, run_ids=[str(uuid4())], actor_user_id="actor", mapping_mode="native"
            )
        self.assertEqual(package.filename, artifact.filename)
        self.assertEqual(package.content, artifact.content)

    def test_addresses_normalized_and_header_injection_rejected(self):
        self.assertEqual(normalize_recipients([" GIS@nnc.kz ", "gis@nnc.kz"]), ["gis@nnc.kz"])
        with self.assertRaises(HTTPException):
            normalize_recipients(["gis@nnc.kz\r\nBcc: stolen@example.com"])


class ReportDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        user = AppUser(email="analyst@nnc.kz", role="analyst")
        self.db.add(user)
        self.db.commit()
        self.actor_id = user.id
        save_recipients(self.db, ["gis@nnc.kz", "lab@nnc.kz"], self.actor_id)
        self.settings = Settings(smtp_host="unused")
        self.package = ReportPackage(
            "reports.zip",
            "application/zip",
            b"reports",
            [str(uuid4())],
            [str(uuid4())],
            2,
            sectors=[
                {
                    "site_name": "Сары-Узень",
                    "site_code": "SAR",
                    "sector": "101-X10",
                    "detector": "ORTEC-12",
                    "measurement_date": "2026-06-06",
                    "profile_name": "Cs-137",
                    "profile_version": "1",
                    "algorithm_version": "test-1",
                    "result_count": 2,
                    "filename": "sector-101.xlsx",
                    "analysis_run_id": "run-101",
                    "export_id": "export-101",
                }
            ],
        )

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_smtp_receives_selected_addresses_and_attachment_and_history(self):
        with patch("pgss.web.reports.smtplib.SMTP") as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value = {}
            result = deliver_report(
                self.db,
                self.settings,
                package=self.package,
                recipients=["gis@nnc.kz"],
                actor_id=self.actor_id,
            )
            message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        self.assertEqual(message["To"], "gis@nnc.kz")
        attachment = next(message.iter_attachments())
        self.assertEqual(attachment.get_filename(), "reports.zip")
        self.assertEqual(attachment.get_payload(decode=True), b"reports")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(self.db.scalar(select(ReportDelivery)).export_ids, self.package.export_ids)
        body = message.get_body(preferencelist=("plain",)).get_content()
        for value in (
            "Сары-Узень",
            "101-X10",
            "ORTEC-12",
            "2026-06-06",
            "Паспорт отправки",
            "Исходный CPS",
            "sector-101.xlsx",
            "analyst@nnc.kz",
        ):
            self.assertIn(value, body)
        stored = self.db.scalar(select(ReportDelivery)).passport
        self.assertEqual(stored["sectors"], self.package.sectors)
        self.assertEqual(stored["filename"], "reports.zip")
        # Historical passport is a snapshot, even after the author's account is edited.
        self.db.get(AppUser, self.actor_id).email = "renamed@nnc.kz"
        self.db.commit()
        history = list_deliveries(self.db)[0]
        self.assertEqual(history["created_by"], "analyst@nnc.kz")
        self.assertEqual(history["passport"]["sectors"][0]["sector"], "101-X10")

    def test_smtp_failure_is_recorded(self):
        with patch("pgss.web.reports.smtplib.SMTP", side_effect=smtplib.SMTPException("failed")):
            result = deliver_report(
                self.db,
                self.settings,
                package=self.package,
                recipients=["gis@nnc.kz"],
                actor_id=self.actor_id,
            )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.db.scalar(select(ReportDelivery)).status, "failed")

    def test_partial_recipient_refusal_is_not_reported_as_full_success(self):
        with patch("pgss.web.reports.smtplib.SMTP") as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value = {
                "lab@nnc.kz": (550, b"No mailbox")
            }
            result = deliver_report(
                self.db,
                self.settings,
                package=self.package,
                recipients=["gis@nnc.kz", "lab@nnc.kz"],
                actor_id=self.actor_id,
            )
        self.assertEqual(result["status"], "partial")
        self.assertIn("lab@nnc.kz", result["error"])


class ReportApiTests(unittest.TestCase):
    def test_permissions_csrf_and_recipient_selection(self):
        settings = Settings(
            database_url="sqlite:///:memory:",
            secret="test-secret-longer-than-32-characters",
            origin="http://testserver",
            secure_cookie=False,
            bootstrap_admins="admin@nnc.kz",
        )
        with (
            patch("pgss.web.auth.send_mail") as mail,
            TestClient(create_app(settings, create_schema=True)) as client,
        ):
            origin = {"origin": "http://testserver"}
            self.assertEqual(client.get("/api/settings/report-recipients").status_code, 401)
            client.post("/api/auth/request", json={"username": "admin"}, headers=origin)
            code = mail.call_args.args[2]
            login = client.post(
                "/api/auth/verify", json={"username": "admin", "code": code}, headers=origin
            )
            headers = {**origin, "X-CSRF-Token": login.json()["csrf"]}
            self.assertEqual(
                client.put(
                    "/api/settings/report-recipients", json={"emails": []}, headers=origin
                ).status_code,
                403,
            )
            response = client.put(
                "/api/settings/report-recipients", json={"emails": ["gis@nnc.kz"]}, headers=headers
            )
            self.assertEqual(response.json(), {"emails": ["gis@nnc.kz"]})
            batch_id = str(uuid4())
            with patch(
                "pgss.web.app.list_batch_analysis_runs",
                return_value={"batch_id": batch_id, "items": []},
            ) as runs:
                response = client.get(f"/api/analysis/batches/{batch_id}/runs")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"batch_id": batch_id, "items": []})
                self.assertEqual(runs.call_args.args[1], batch_id)
            self.assertEqual(client.get("/api/analysis/batches/invalid-id/runs").status_code, 422)
            run_id = str(uuid4())
            with patch(
                "pgss.web.app.get_sector_map", return_value={"run_id": run_id, "points": []}
            ) as map_api:
                response = client.get(
                    f"/api/analysis/runs/{run_id}/map?layer=Cs-137&size=64&radius_m=20&include_repaired=false"
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(map_api.call_args.args[1], run_id)
                self.assertEqual(
                    map_api.call_args.kwargs,
                    {"layer": "Cs-137", "size": 64, "radius_m": 20.0, "include_repaired": False},
                )
            with patch("pgss.web.app.build_report_package") as build:
                response = client.post(
                    "/api/reports/email",
                    headers=headers,
                    json={"run_ids": [str(uuid4())], "recipients": ["unknown@nnc.kz"]},
                )
                self.assertEqual(response.status_code, 422)
                build.assert_not_called()
            package = ReportPackage(
                "two_sectors.zip",
                "application/zip",
                b"zip",
                [str(uuid4()), str(uuid4())],
                [str(uuid4()), str(uuid4())],
                24,
            )
            with patch("pgss.web.app.build_report_package", return_value=package):
                response = client.post(
                    "/api/reports/download", headers=headers, json={"run_ids": package.run_ids}
                )
            self.assertEqual(response.content, b"zip")
            self.assertEqual(response.headers["X-Sector-Count"], "2")
            self.assertEqual(client.get("/api/reports/deliveries").json(), {"items": []})


if __name__ == "__main__":
    unittest.main()
