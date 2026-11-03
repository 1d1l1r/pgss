from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse


def _env_bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).casefold() == "true"


@dataclass(slots=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "")
    secret: str = os.getenv("PGSS_SECRET", "")
    origin: str = os.getenv("PGSS_ORIGIN", "http://127.0.0.1:8010")
    secure_cookie: bool = _env_bool("PGSS_SECURE_COOKIE", "true")
    allow_insecure_origin: bool = _env_bool("PGSS_ALLOW_INSECURE_ORIGIN", "false")
    email_domain: str = os.getenv("PGSS_EMAIL_DOMAIN", "nnc.kz")
    smtp_host: str = os.getenv("SMTP_HOST", "127.0.0.1")
    smtp_port: int = int(os.getenv("SMTP_PORT", "1029"))
    smtp_from: str = os.getenv("SMTP_FROM", "PGSS <noreply@pgss.local>")
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_starttls: bool = _env_bool("SMTP_STARTTLS", "false")
    smtp_ssl: bool = _env_bool("SMTP_SSL", "false")
    staging_root: str = os.getenv("PGSS_STAGING_ROOT", "/tmp/pgss-staging")
    max_upload_bytes: int = int(os.getenv("PGSS_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
    bootstrap_admins: str = os.getenv("PGSS_BOOTSTRAP_ADMINS", "")

    @property
    def bootstrap_admin_emails(self) -> set[str]:
        return {
            item.strip().casefold()
            for item in self.bootstrap_admins.split(",")
            if item.strip()
        }

    def validate(self) -> None:
        if len(self.secret) < 32 or not self.database_url:
            raise RuntimeError(
                "Configure DATABASE_URL and a random PGSS_SECRET (32+ characters)"
            )
        host = urlparse(self.origin).hostname
        if (
            not self.secure_cookie
            and host not in {"127.0.0.1", "localhost", "testserver"}
            and not self.allow_insecure_origin
        ):
            raise RuntimeError("Non-local PGSS requires HTTPS and secure cookies")
