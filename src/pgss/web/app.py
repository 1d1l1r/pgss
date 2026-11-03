from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.concurrency import run_in_threadpool

from pgss.web import access, auth, chartmap, gk_imports, roseplot
from pgss.web.config import Settings
from pgss.web.exporter import (
    create_csv_export,
    create_xlsx_export,
    list_analysis_results,
    list_history,
    load_stored_export,
)
from pgss.web.importer import confirm_import
from pgss.web.legends import get_chartmap_scales, get_legends, save_chartmap_scale, save_legend
from pgss.web.maps import get_sector_map
from pgss.web.models import (
    Base,
    ChartMapProject,
    GKImportBatch,
    GKRawFile,
    MapLegendSettings,
    ReportDelivery,
    ReportRecipients,
    RosePlotProject,
    UserAccessChange,
    UserSectionAccess,
    UserSession,
)
from pgss.web.processor import (
    get_analysis_run,
    get_analysis_spectrum_detail,
    get_calibration_diagnostics,
    list_analysis_spectra,
    list_batch_analysis_runs,
    list_batches,
    run_analysis,
)
from pgss.web.reports import (
    build_report_package,
    deliver_report,
    get_recipients,
    list_deliveries,
    normalize_recipients,
    save_recipients,
)
from pgss.web.staging import (
    create_stage,
    get_stage,
    preview_payload,
    preview_stage,
    store_upload,
)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class VerifyInput(LoginInput):
    code: str = Field(pattern=r"^\d{6}$")


class StageInput(BaseModel):
    mode: Literal["single_sector", "multi_sector"]
    root_name: str = Field(min_length=1, max_length=255)


class ConfirmImportInput(BaseModel):
    site_code: str = Field(min_length=1, max_length=100)
    site_name: str = Field(min_length=1, max_length=255)
    detector_code: str = Field(min_length=1, max_length=50)
    survey_mode: Literal["continuous", "discrete"]
    coordinate_mode: Literal["embedded_gnss", "discrete_grid", "mixed"]
    measurement_date: date | None = None
    campaign_or_shift: str | None = Field(default=None, max_length=255)
    operator_comment: str | None = Field(default=None, max_length=2000)
    sector_name: str | None = Field(default=None, max_length=255)
    sector_overrides: dict[str, str] = Field(default_factory=dict)
    timezone: str = Field(default="Asia/Qyzylorda", max_length=100)


class AnalysisRunInput(BaseModel):
    batch_id: str


class ExportInput(BaseModel):
    mapping_mode: Literal["native", "nonpositive_to_sector_mean"] = "native"


class LegendLevelInput(BaseModel):
    value: float
    color: str = Field(max_length=7)
    opacity: float = Field(default=1, ge=0, le=1)


class LegendInput(BaseModel):
    id: str | None = Field(default=None, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    layer: str = Field(min_length=1, max_length=50)
    levels: list[LegendLevelInput] = Field(min_length=2, max_length=40)
    make_default: bool = False
    revision: int = Field(ge=0)


class ChartMapScaleInput(BaseModel):
    id: UUID | None = None
    name: str = Field(min_length=1, max_length=100)
    mode: Literal["steps", "gradient"]
    levels: list[LegendLevelInput] = Field(min_length=2, max_length=40)
    revision: int = Field(ge=0)


class ReportPackageInput(ExportInput):
    run_ids: list[UUID] = Field(min_length=1, max_length=100)
    format: Literal["xlsx", "csv"] = "xlsx"


class RecipientsInput(BaseModel):
    emails: list[str] = Field(max_length=100)


class SendReportInput(ReportPackageInput):
    recipients: list[str] = Field(min_length=1, max_length=100)


def create_app(settings: Settings | None = None, *, create_schema: bool = False) -> FastAPI:
    settings = settings or Settings()
    settings.validate()
    engine_options = {"pool_pre_ping": True}
    if settings.database_url.startswith("sqlite"):
        engine_options.update(
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    engine = create_engine(settings.database_url, **engine_options)
    sessions = sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if create_schema:
            Base.metadata.create_all(engine)
        ReportRecipients.__table__.create(engine, checkfirst=True)
        ReportDelivery.__table__.create(engine, checkfirst=True)
        MapLegendSettings.__table__.create(engine, checkfirst=True)
        ChartMapProject.__table__.create(engine, checkfirst=True)
        RosePlotProject.__table__.create(engine, checkfirst=True)
        for model in (UserSectionAccess, UserAccessChange, GKImportBatch, GKRawFile):
            model.__table__.create(engine, checkfirst=True)
        if engine.dialect.name == "postgresql":
            with engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE report_delivery ADD COLUMN IF NOT EXISTS passport json")
                )
                connection.execute(
                    text("ALTER TABLE export_run ADD COLUMN IF NOT EXISTS output_filename text")
                )
                connection.execute(
                    text("ALTER TABLE export_run ADD COLUMN IF NOT EXISTS output_media_type text")
                )
                connection.execute(
                    text("ALTER TABLE export_run ADD COLUMN IF NOT EXISTS output_content bytea")
                )
        yield
        engine.dispose()

    app = FastAPI(title="PGSS", version="0.1.0", lifespan=lifespan)
    app.state.sessions = sessions
    app.state.settings = settings

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        if (
            request.url.path.startswith("/api/")
            and request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("origin") != settings.origin
        ):
            return JSONResponse({"detail": "Недопустимый источник запроса."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def dbdep():
        with sessions() as db:
            yield db

    def userdep(request: Request, db: Session = Depends(dbdep)):
        return auth.current(db, request, settings)

    def importerdep(identity=Depends(userdep), db: Session = Depends(dbdep)):
        access.require(db, identity[0], "spectra", operation="import")
        return identity

    def analystdep(identity=Depends(userdep), db: Session = Depends(dbdep)):
        access.require(db, identity[0], "spectra", operation="analyze")
        return identity

    def exporterdep(identity=Depends(userdep), db: Session = Depends(dbdep)):
        access.require(db, identity[0], "spectra", operation="export")
        return identity

    def admindep(identity=Depends(userdep)):
        if identity[0].role != "admin":
            raise HTTPException(403, "Управление пользователями доступно администратору.")
        return identity

    def section_dependency(section, write=False):
        def dependency(identity=Depends(userdep), db: Session = Depends(dbdep)):
            access.require(db, identity[0], section, write=write)
            return identity

        return dependency

    spectraread = section_dependency("spectra")
    chartread, chartwrite = section_dependency("chartmap"), section_dependency("chartmap", True)
    roseread, rosewrite = section_dependency("roseplot"), section_dependency("roseplot", True)

    def sharedread(identity=Depends(userdep), db: Session = Depends(dbdep)):
        if not any(
            item["view"] for item in access.permissions(db, identity[0])["capabilities"].values()
        ):
            raise HTTPException(403, "Нет доступа к разделам.")
        return identity

    def gkscalewrite(identity=Depends(userdep), db: Session = Depends(dbdep)):
        caps = access.permissions(db, identity[0])["capabilities"]
        if not any(caps[key]["manage"] for key in ("chartmap", "roseplot")):
            raise HTTPException(403, "Изменение шкал доступно управляющему разделом ГК.")
        return identity

    @app.get("/api/admin/users")
    def admin_users(
        page: int = 1,
        size: int = 20,
        search: str = "",
        identity=Depends(admindep),
        db: Session = Depends(dbdep),
    ):
        if page < 1 or not 1 <= size <= 100 or len(search) > 254:
            raise HTTPException(422, "Проверьте параметры списка.")
        return access.list_users(db, page, size, search)

    @app.post("/api/admin/users")
    def admin_add_user(
        body: access.NewUserInput, identity=Depends(admindep), db: Session = Depends(dbdep)
    ):
        return access.save_user(db, identity[0].id, body, domain=settings.email_domain)

    @app.put("/api/admin/users/{user_id}")
    def admin_update_user(
        user_id: UUID,
        body: access.UserInput,
        identity=Depends(admindep),
        db: Session = Depends(dbdep),
    ):
        return access.save_user(db, identity[0].id, body, user_id=user_id)

    @app.get("/api/admin/access-history")
    def admin_access_history(
        page: int = 1, size: int = 20, identity=Depends(admindep), db: Session = Depends(dbdep)
    ):
        if page < 1 or not 1 <= size <= 100:
            raise HTTPException(422, "Проверьте страницу и размер списка.")
        return access.list_changes(db, page, size)

    @app.get("/api/health")
    def health(db: Session = Depends(dbdep)):
        db.execute(select(1))
        return {"status": "ok", "name": "PGSS"}

    @app.post("/api/auth/request")
    def request_login(body: LoginInput, request: Request, db: Session = Depends(dbdep)):
        return auth.request_code(
            db, settings, body.username, request.client.host if request.client else ""
        )

    @app.post("/api/auth/verify")
    def verify_login(
        body: VerifyInput,
        request: Request,
        response: Response,
        db: Session = Depends(dbdep),
    ):
        user, session, token = auth.verify_code(
            db,
            settings,
            body.username,
            body.code,
            request.client.host if request.client else "",
        )
        previous = request.cookies.get(auth.COOKIE)
        if previous:
            previous_hash = auth.digest(settings.secret, previous)
            old = db.scalar(select(UserSession).where(UserSession.token_hash == previous_hash))
            if old:
                db.delete(old)
                db.commit()
        response.set_cookie(
            auth.COOKIE,
            token,
            max_age=auth.SESSION_SECONDS,
            httponly=True,
            secure=settings.secure_cookie,
            samesite="lax",
            path="/",
        )
        return {
            "email": user.email,
            "id": user.id,
            "role": user.role,
            **access.permissions(db, user),
            "csrf": session.csrf_token,
            "expires_at": session.expires_at,
        }

    @app.get("/api/auth/me")
    def me(identity=Depends(userdep), db: Session = Depends(dbdep)):
        user, session = identity
        return {
            "email": user.email,
            "id": user.id,
            "role": user.role,
            **access.permissions(db, user),
            "csrf": session.csrf_token,
            "expires_at": session.expires_at,
        }

    @app.post("/api/auth/logout")
    def logout(response: Response, identity=Depends(userdep), db: Session = Depends(dbdep)):
        db.delete(identity[1])
        db.commit()
        response.delete_cookie(auth.COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/reference/detectors")
    def detectors(identity=Depends(spectraread), db: Session = Depends(dbdep)):
        del identity
        rows = db.execute(
            text(
                "SELECT code, scintillator_material, crystal_dimensions, crystal_serial, "
                "digitizer_serial, identification_status FROM detector_system "
                "WHERE is_active ORDER BY code"
            )
        ).mappings()
        return [dict(row) for row in rows]

    @app.post("/api/imports/staging")
    def begin_stage(
        body: StageInput,
        identity=Depends(importerdep),
        db: Session = Depends(dbdep),
    ):
        stage = create_stage(db, identity[0].id, body.mode, body.root_name)
        return {
            "id": stage.id,
            "mode": stage.mode,
            "root_name": stage.root_name,
            "status": stage.status,
        }

    @app.post("/api/imports/staging/{stage_id}/files")
    def upload_stage_file(
        stage_id: str,
        relative_path: str = Form(...),
        file: UploadFile = File(...),
        identity=Depends(importerdep),
        db: Session = Depends(dbdep),
    ):
        stage = get_stage(
            db,
            stage_id,
            identity[0].id,
            is_admin=identity[0].role == "admin",
        )
        row = store_upload(
            db,
            stage,
            settings.staging_root,
            relative_path,
            file.file,
            settings.max_upload_bytes,
        )
        return {"relative_path": row.relative_path, "byte_size": row.byte_size}

    @app.get("/api/imports/staging/{stage_id}/preview")
    def get_preview(
        stage_id: str,
        detector_code: str | None = None,
        sector_name: str | None = None,
        identity=Depends(importerdep),
        db: Session = Depends(dbdep),
    ):
        stage = get_stage(
            db,
            stage_id,
            identity[0].id,
            is_admin=identity[0].role == "admin",
        )
        previews = preview_stage(
            db,
            stage,
            settings.staging_root,
            detector_code=detector_code,
            sector_name=sector_name,
        )
        return {"stage_id": stage.id, **preview_payload(previews)}

    @app.post("/api/imports/staging/{stage_id}/confirm")
    def confirm_stage(
        stage_id: str,
        body: ConfirmImportInput,
        request: Request,
        identity=Depends(importerdep),
        db: Session = Depends(dbdep),
    ):
        stage = get_stage(
            db,
            stage_id,
            identity[0].id,
            is_admin=identity[0].role == "admin",
        )
        return confirm_import(
            db,
            stage,
            settings.staging_root,
            identity[0].id,
            body.model_dump(mode="json"),
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )

    @app.get("/api/analysis/batches")
    def analysis_batches(identity=Depends(spectraread), db: Session = Depends(dbdep)):
        del identity
        return list_batches(db)

    @app.post("/api/analysis/runs")
    def start_analysis(
        body: AnalysisRunInput,
        request: Request,
        identity=Depends(analystdep),
        db: Session = Depends(dbdep),
    ):
        return run_analysis(
            db,
            batch_id=body.batch_id,
            actor_user_id=identity[0].id,
            window_sizes=[1],
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )

    @app.get("/api/analysis/batches/{batch_id}/runs")
    def batch_analysis_runs(
        batch_id: UUID,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        return list_batch_analysis_runs(db, str(batch_id))

    @app.get("/api/analysis/runs/{run_id}")
    def analysis_run(run_id: str, identity=Depends(spectraread), db: Session = Depends(dbdep)):
        del identity
        return get_analysis_run(db, run_id)

    @app.get("/api/analysis/runs/{run_id}/calibration")
    def calibration_diagnostics(
        run_id: str,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        del identity
        return get_calibration_diagnostics(db, run_id)

    @app.get("/api/analysis/runs/{run_id}/spectra")
    def analysis_spectra(
        run_id: str,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        del identity
        return list_analysis_spectra(db, run_id)

    @app.get("/api/analysis/runs/{run_id}/spectra/{spectrum_id}")
    def analysis_spectrum_detail(
        run_id: str,
        spectrum_id: str,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        del identity
        return get_analysis_spectrum_detail(db, run_id, spectrum_id)

    @app.get("/api/analysis/runs/{run_id}/results")
    def analysis_results(
        run_id: str,
        limit: int = 200,
        offset: int = 0,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        del identity
        return list_analysis_results(
            db,
            run_id,
            limit=min(max(limit, 1), 500),
            offset=max(offset, 0),
        )

    @app.get("/api/analysis/runs/{run_id}/map")
    def sector_map(
        run_id: UUID,
        layer: str = "total",
        size: int = 128,
        radius_m: float | None = None,
        include_repaired: bool = True,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        return get_sector_map(
            db,
            str(run_id),
            layer=layer,
            size=size,
            radius_m=radius_m,
            include_repaired=include_repaired,
        )

    @app.post("/api/analysis/runs/{run_id}/exports/csv")
    def export_csv(
        run_id: str,
        body: ExportInput,
        request: Request,
        identity=Depends(exporterdep),
        db: Session = Depends(dbdep),
    ):
        artifact = create_csv_export(
            db,
            run_id=run_id,
            actor_user_id=identity[0].id,
            mapping_mode=body.mapping_mode,
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        return StreamingResponse(
            iter([artifact.content]),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{artifact.filename}"',
                "X-Export-Run-Id": artifact.export_run_id,
                "X-Output-SHA256": artifact.sha256_hex,
                "X-Result-Count": str(artifact.result_count),
            },
        )

    @app.post("/api/analysis/runs/{run_id}/exports/xlsx")
    def export_xlsx(
        run_id: str,
        body: ExportInput,
        request: Request,
        identity=Depends(exporterdep),
        db: Session = Depends(dbdep),
    ):
        artifact = create_xlsx_export(
            db,
            run_id=run_id,
            actor_user_id=identity[0].id,
            mapping_mode=body.mapping_mode,
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        return StreamingResponse(
            iter([artifact.content]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{artifact.filename}"',
                "X-Export-Run-Id": artifact.export_run_id,
                "X-Output-SHA256": artifact.sha256_hex,
                "X-Result-Count": str(artifact.result_count),
            },
        )

    @app.get("/api/history")
    def history(
        limit: int = 10, page: int = 1, identity=Depends(spectraread), db: Session = Depends(dbdep)
    ):
        del identity
        return list_history(db, limit=limit, page=page)

    @app.get("/api/settings/report-recipients")
    def report_recipients(identity=Depends(spectraread), db: Session = Depends(dbdep)):
        return {"emails": get_recipients(db)}

    @app.get("/api/settings/map-legends")
    def map_legends(identity=Depends(sharedread), db: Session = Depends(dbdep)):
        return get_legends(db)

    @app.post("/api/settings/map-legends")
    def update_map_legend(
        body: LegendInput, identity=Depends(exporterdep), db: Session = Depends(dbdep)
    ):
        return save_legend(
            db,
            preset_id=body.id,
            name=body.name,
            layer=body.layer,
            levels=[level.model_dump() for level in body.levels],
            make_default=body.make_default,
            revision=body.revision,
            actor_id=identity[0].id,
        )

    @app.put("/api/settings/report-recipients")
    def update_report_recipients(
        body: RecipientsInput,
        identity=Depends(exporterdep),
        db: Session = Depends(dbdep),
    ):
        return {"emails": save_recipients(db, body.emails, identity[0].id)}

    @app.post("/api/reports/download")
    def download_report_package(
        body: ReportPackageInput,
        request: Request,
        identity=Depends(exporterdep),
        db: Session = Depends(dbdep),
    ):
        package = build_report_package(
            db,
            run_ids=[str(item) for item in body.run_ids],
            actor_user_id=identity[0].id,
            mapping_mode=body.mapping_mode,
            format=body.format,
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        return StreamingResponse(
            iter([package.content]),
            media_type=package.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{package.filename}"',
                "X-Export-Run-Ids": ",".join(package.export_ids),
                "X-Sector-Count": str(len(package.run_ids)),
                "X-Result-Count": str(package.result_count),
            },
        )

    @app.post("/api/reports/email")
    def email_report_package(
        body: SendReportInput,
        request: Request,
        identity=Depends(exporterdep),
        db: Session = Depends(dbdep),
    ):
        recipients = normalize_recipients(body.recipients)
        if not set(recipients).issubset(get_recipients(db)):
            raise HTTPException(422, "Выберите получателей из сохранённого списка.")
        package = build_report_package(
            db,
            run_ids=[str(item) for item in body.run_ids],
            actor_user_id=identity[0].id,
            mapping_mode=body.mapping_mode,
            format=body.format,
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        return deliver_report(
            db, settings, package=package, recipients=recipients, actor_id=identity[0].id
        )

    @app.get("/api/reports/deliveries")
    def report_deliveries(identity=Depends(spectraread), db: Session = Depends(dbdep)):
        return {"items": list_deliveries(db)}

    @app.get("/api/exports/{export_id}/download")
    def download_stored_export(
        export_id: str,
        identity=Depends(spectraread),
        db: Session = Depends(dbdep),
    ):
        del identity
        artifact = load_stored_export(db, export_id)
        return StreamingResponse(
            iter([artifact.content]),
            media_type=artifact.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{artifact.filename}"',
                "X-Export-Run-Id": artifact.export_run_id,
                "X-Output-SHA256": artifact.sha256_hex,
                "X-Result-Count": str(artifact.result_count),
            },
        )

    def gkread(
        kind: Literal["chartmap", "roseplot"],
        identity=Depends(userdep),
        db: Session = Depends(dbdep),
    ):
        access.require(db, identity[0], kind)
        return identity

    def gkwrite(
        kind: Literal["chartmap", "roseplot"],
        identity=Depends(gkread),
        db: Session = Depends(dbdep),
    ):
        access.require(db, identity[0], kind, write=True)
        return identity

    @app.post("/api/gk/{kind}/imports")
    def gk_import_create(
        kind: Literal["chartmap", "roseplot"],
        metadata: str = Form(...),
        files: list[UploadFile] = File(default=[]),
        identity=Depends(gkwrite),
        db: Session = Depends(dbdep),
    ):
        try:
            if len(metadata) > 4_000_000:
                raise HTTPException(413, "Слишком большой паспорт импорта.")
            body = gk_imports.ImportInput.model_validate_json(metadata)
            return gk_imports.store_import(db, kind, identity[0].id, body, files)
        except ValidationError as exc:
            db.rollback()
            raise HTTPException(
                422, "Проверьте паспорт, названия скважин и параметры ручной вставки."
            ) from exc
        finally:
            for file in files:
                file.file.close()

    @app.get("/api/gk/{kind}/import-options")
    def gk_import_options(
        kind: Literal["chartmap", "roseplot"],
        identity=Depends(gkread),
        db: Session = Depends(dbdep),
    ):
        return gk_imports.import_options(db, kind)

    @app.get("/api/gk/{kind}/imports")
    def gk_import_list(
        kind: Literal["chartmap", "roseplot"],
        page: int = 1,
        size: int = 20,
        search: str = "",
        year: int | None = None,
        site: str = "",
        identity=Depends(gkread),
        db: Session = Depends(dbdep),
    ):
        if (
            page < 1
            or not 1 <= size <= 100
            or len(search) > 150
            or len(site) > 150
            or year is not None
            and not 1900 <= year <= 2200
        ):
            raise HTTPException(422, "Проверьте фильтры списка импортов.")
        return gk_imports.list_imports(db, kind, page, size, search, year, site)

    @app.get("/api/gk/{kind}/imports/{batch_id}")
    def gk_import_get(
        kind: Literal["chartmap", "roseplot"],
        batch_id: UUID,
        identity=Depends(gkread),
        db: Session = Depends(dbdep),
    ):
        return gk_imports.get_import(db, kind, batch_id)

    @app.get("/api/gk/{kind}/imports/{batch_id}/files/{file_id}")
    def gk_file_download(
        kind: Literal["chartmap", "roseplot"],
        batch_id: UUID,
        file_id: UUID,
        identity=Depends(gkread),
        db: Session = Depends(dbdep),
    ):
        item = gk_imports.get_file(db, kind, batch_id, file_id)
        return Response(
            content=item.content,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(item.filename, safe='')}",
                "X-Content-SHA256": item.sha256.hex(),
            },
        )

    @app.post("/api/roseplot/parse")
    def roseplot_parse(body: roseplot.AngularInput, identity=Depends(roseread)):
        return roseplot.parse_text(body)

    @app.post("/api/roseplot/files")
    async def roseplot_file(file: UploadFile = File(...), identity=Depends(roseread)):
        try:
            content = await file.read(10 * 1024 * 1024 + 1)
        finally:
            await file.close()
        if len(content) > 10 * 1024 * 1024:
            raise HTTPException(422, "Файл больше 10 МиБ.")
        filename = Path((file.filename or "report.xlsx").replace("\\", "/")).name[:200]
        return await run_in_threadpool(roseplot.parse_excel, content, filename)

    @app.get("/api/roseplot/projects")
    def roseplot_projects(
        page: int = 1, size: int = 20, identity=Depends(roseread), db: Session = Depends(dbdep)
    ):
        if page < 1 or not 1 <= size <= 100:
            raise HTTPException(422, "Проверьте страницу и размер списка.")
        return chartmap.list_projects(db, page, size, model=RosePlotProject)

    @app.get("/api/roseplot/projects/{project_id}")
    def roseplot_project(
        project_id: UUID, identity=Depends(roseread), db: Session = Depends(dbdep)
    ):
        item = db.get(RosePlotProject, str(project_id))
        if item is None:
            raise HTTPException(404, "Проект не найден.")
        return chartmap.project_payload(db, item)

    @app.post("/api/roseplot/projects")
    def roseplot_create(
        body: roseplot.ProjectInput, identity=Depends(rosewrite), db: Session = Depends(dbdep)
    ):
        return chartmap.save_project(db, body, identity[0].id, model=RosePlotProject)

    @app.put("/api/roseplot/projects/{project_id}")
    def roseplot_update(
        project_id: UUID,
        body: roseplot.ProjectInput,
        identity=Depends(rosewrite),
        db: Session = Depends(dbdep),
    ):
        return chartmap.save_project(db, body, identity[0].id, project_id, model=RosePlotProject)

    @app.get("/api/chartmap/scales")
    def chartmap_scales(identity=Depends(sharedread), db: Session = Depends(dbdep)):
        return get_chartmap_scales(db)

    @app.post("/api/chartmap/scales")
    def chartmap_scale_save(
        body: ChartMapScaleInput, identity=Depends(gkscalewrite), db: Session = Depends(dbdep)
    ):
        return save_chartmap_scale(
            db,
            preset_id=str(body.id) if body.id else None,
            name=body.name,
            mode=body.mode,
            levels=[level.model_dump() for level in body.levels],
            revision=body.revision,
            actor_id=identity[0].id,
        )

    @app.post("/api/chartmap/parse")
    def chartmap_parse(body: chartmap.DepthInput, identity=Depends(chartread)):
        return chartmap.parse_text(body)

    @app.post("/api/chartmap/files")
    async def chartmap_file(file: UploadFile = File(...), identity=Depends(chartread)):
        content = await file.read(10 * 1024 * 1024 + 1)
        await file.close()
        if len(content) > 10 * 1024 * 1024:
            raise HTTPException(413, "Максимальный размер Excel — 10 МБ.")
        # File readers are CPU work and must not block the async event loop.
        filename = Path((file.filename or "data.xls").replace("\\", "/")).name[:150]
        return await run_in_threadpool(chartmap.parse_excel, content, filename)

    @app.get("/api/chartmap/projects")
    def chartmap_projects(
        page: int = 1, size: int = 20, identity=Depends(chartread), db: Session = Depends(dbdep)
    ):
        if page < 1 or not 1 <= size <= 100:
            raise HTTPException(422, "Некорректная страница.")
        return chartmap.list_projects(db, page, size)

    @app.get("/api/chartmap/projects/{project_id}")
    def chartmap_project(
        project_id: UUID, identity=Depends(chartread), db: Session = Depends(dbdep)
    ):
        item = db.get(ChartMapProject, str(project_id))
        if item is None:
            raise HTTPException(404, "Проект не найден.")
        return chartmap.project_payload(db, item)

    @app.post("/api/chartmap/projects")
    def chartmap_create(
        body: chartmap.ProjectInput, identity=Depends(chartwrite), db: Session = Depends(dbdep)
    ):
        return chartmap.save_project(db, body, identity[0].id)

    @app.put("/api/chartmap/projects/{project_id}")
    def chartmap_update(
        project_id: UUID,
        body: chartmap.ProjectInput,
        identity=Depends(chartwrite),
        db: Session = Depends(dbdep),
    ):
        return chartmap.save_project(db, body, identity[0].id, project_id)

    static_directory = Path(__file__).with_name("static")
    app.mount("/", StaticFiles(directory=static_directory, html=True), name="static")

    return app
