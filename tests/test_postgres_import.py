from __future__ import annotations

import io
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from pgss.web.importer import confirm_import
from pgss.web.models import AppUser
from pgss.web.processor import run_analysis
from pgss.web.staging import create_stage, store_upload


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_FILE = (
    ROOT
    / "SAMPLE"
    / "Files"
    / "101-2-X10_скрипников_13.06.2022-13.06.2022_Labr-10_06062026085003.csv"
)
TEST_DATABASE_URL = os.getenv("PGSS_TEST_DATABASE_URL")
CALIBRATION_FILE = next(
    (ROOT / "SAMPLE" / "Files" / "Sectors" / "101-X10" / "Cal").glob("*.csv"), None
)


@unittest.skipUnless(
    TEST_DATABASE_URL and SAMPLE_FILE.is_file() and CALIBRATION_FILE,
    "PostgreSQL integration requires PGSS_TEST_DATABASE_URL and local SAMPLE fixtures",
)
class PostgreSqlImportTests(unittest.TestCase):
    def test_confirm_persists_raw_measurement_calibration_and_log(self) -> None:
        engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
        token = uuid.uuid4().hex[:12]
        with tempfile.TemporaryDirectory() as staging_root, Session(engine) as db:
            user = AppUser(email=f"integration-{token}@nnc.kz", role="admin")
            db.add(user)
            db.commit()
            db.refresh(user)
            stage = create_stage(db, user.id, "single_sector", "Sector-101")
            spectrum_bytes = SAMPLE_FILE.read_bytes()
            uploads = {
                f"Sector-101/{SAMPLE_FILE.name}": spectrum_bytes,
                "Sector-101/Cal/calibration.csv": CALIBRATION_FILE.read_bytes(),
                "Sector-101/Log/device.log": b"integration log",
                "Sector-101/broken.csv": b"not a spectrum",
            }
            for relative_path, content in uploads.items():
                store_upload(
                    db,
                    stage,
                    staging_root,
                    relative_path,
                    io.BytesIO(content),
                    10 * 1024 * 1024,
                )

            result = confirm_import(
                db,
                stage,
                staging_root,
                user.id,
                {
                    "site_code": f"TEST-{token}",
                    "site_name": "Integration test site",
                    "detector_code": "ORTEC-12",
                    "survey_mode": "continuous",
                    "coordinate_mode": "embedded_gnss",
                    "measurement_date": "2026-06-06",
                    "campaign_or_shift": "integration",
                    "operator_comment": "automatic test",
                    "sector_name": "101-X10",
                    "sector_overrides": {},
                    "timezone": "Asia/Qyzylorda",
                },
                ip="127.0.0.1",
                user_agent="unittest",
            )
            self.assertEqual(result["measurement_files"], 1)
            self.assertEqual(result["calibration_files"], 1)
            self.assertEqual(result["log_files"], 1)
            self.assertEqual(result["excluded_files"], 1)
            batch_id = result["batch_ids"][0]
            raw_count = db.execute(
                text("SELECT count(*) FROM raw_file WHERE batch_id = :batch"),
                {"batch": batch_id},
            ).scalar_one()
            self.assertEqual(raw_count, 4)
            spectrum_length = db.execute(
                text(
                    "SELECT array_length(s.counts, 1) FROM spectrum s "
                    "JOIN measurement m ON m.id = s.measurement_id "
                    "JOIN raw_file r ON r.id = m.raw_file_id WHERE r.batch_id = :batch"
                ),
                {"batch": batch_id},
            ).scalar_one()
            self.assertEqual(spectrum_length, 1024)
            analysis = run_analysis(
                db,
                batch_id=batch_id,
                actor_user_id=user.id,
                window_sizes=[1],
                ip="127.0.0.1",
                user_agent="unittest",
            )
            self.assertEqual(analysis["status"], "completed")
            self.assertEqual(analysis["summary"]["result_count"], 1)
            self.assertEqual([item["window_size"] for item in analysis["window_summaries"]], [1])
            self.assertEqual(analysis["parameters"]["nuclides"], ["Cs-137"])
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
