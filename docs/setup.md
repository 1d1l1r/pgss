# Run the PGSS web application

[Overview](../README.md) · [Access control](access-and-gk-data.md) · [Architecture](architecture.md)

For a numerical check without Docker or email, start with the
[synthetic survey](../README.md#run-the-example). The web application adds
a FastAPI service, a browser client and a PostgreSQL/PostGIS database.

## Local demonstration

Use Docker Compose v2 in a fresh checkout. Keep the demo separate from working
databases and mail accounts. In a POSIX shell, create a local file with fresh
values. The exclusive file mode protects an existing configuration.

```sh
python - <<'PY'
import secrets
from pathlib import Path

with Path(".env.local").open("x", encoding="utf-8") as stream:
    print("POSTGRES_PASSWORD=" + secrets.token_hex(24), file=stream)
    print("PGSS_SECRET=" + secrets.token_hex(32), file=stream)
    print("PGSS_PORT=127.0.0.1:8010", file=stream)
    print("PGSS_ENV_FILE=.env.local", file=stream)
PY
docker compose -p pgss-demo --env-file .env.local -f compose.yaml -f compose.dev.yaml up --build -d
```

Compose reads `--env-file` for variable substitution. `PGSS_ENV_FILE` selects
the file injected into the API. Use a clean shell because exported variables
can override the file. The development override routes SMTP to Mailpit and
mounts `src` read-only. Use local test data only.

1. Check [API health](http://127.0.0.1:8010/api/health) after the database starts.
2. Open [PGSS](http://127.0.0.1:8010), enter `demo` and click **Получить код**.
3. Open [Mailpit](http://127.0.0.1:8025) and copy the six-digit code into
   **Код из письма**. Click **Войти**. The local demo account has administrator rights.
4. Choose **ПГСС (Спектры)** for spectra, **ГК (Скважины)** for depth profiles
   or **ГК (По углам)** for polar plots. Use **Пользователи и доступ** to review permissions.

To stop the demo while retaining its volumes, run

```sh
docker compose -p pgss-demo --env-file .env.local -f compose.yaml -f compose.dev.yaml down
```

## Configure an installation

Copy [.env.example](../.env.example) to a new `.env` and replace the example values.
Keep credentials outside Git. Review the [detector registry](../db/seed-detectors.sql)
and coordinate conventions for your installation before processing any measurements.

| Setting | Purpose |
| --- | --- |
| `POSTGRES_PASSWORD` | Database password. Compose embeds it in the API URL. A random hexadecimal value avoids URL delimiter issues. |
| `DATABASE_URL` | SQLAlchemy URL for a standalone API. Compose supplies its own URL for the `db` service. |
| `PGSS_SECRET` | Random application secret of at least 32 characters, independent of the database password. |
| `PGSS_ORIGIN`, `PGSS_SECURE_COOKIE` | Exact HTTPS origin and secure cookies for a non-local installation. |
| `PGSS_EMAIL_DOMAIN`, `PGSS_BOOTSTRAP_ADMINS` | Allowed email domain and comma-separated administrator addresses. Check the site's domain labels in the Russian UI before changing domains. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM` | Outgoing mail for sign-in codes and reports. Set authentication and STARTTLS or SSL to match the mail service. |
| `PGSS_STAGING_ROOT`, `PGSS_MAX_UPLOAD_BYTES` | Writable temporary storage and the per-file spectrum upload limit. |
| `PGSS_PORT` | Published API port. Restrict the host binding when using a local reverse proxy. |

Start with `docker compose up --build -d` after configuring the service.
PostgreSQL loads [the schema](../db/schema.sql) and seed data on first volume
initialization only. Changing these files leaves existing installations unchanged.
Review migrations and back up the database before upgrades.

For a standalone API with an existing initialized database, activate your virtual
environment, set a writable staging path and run

```sh
python -m pip install ".[web]"
uvicorn pgss.web.app:create_app --factory --env-file .env --host 127.0.0.1 --port 8010
```

## Troubleshooting

- **No code in Mailpit.** Check that both Compose files are active and the demo
  service uses `mailpit` on port 1025. A code lasts ten minutes.
- **HTTP 403 on a change.** Check the exact browser origin, sign in again if
  necessary and verify workspace permissions.
- **No detector entries.** Check which volume was initialized and whether the
  intended seed ran. Avoid reapplying seed data blindly.
- **HTTP 422 during analysis.** Review the batch preview, calibration inputs
  and [fallback requirements](analysis-method.md#internal-reference-method).
