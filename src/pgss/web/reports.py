from __future__ import annotations

import hashlib
import io
import json
import re
import smtplib
import ssl
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pgss.web.exporter import (
    MappingMode,
    _analysis_rows,
    create_csv_export,
    create_xlsx_export,
)
from pgss.web.models import AppUser, ReportDelivery, ReportRecipients, utcnow


@dataclass(frozen=True)
class ReportPackage:
    filename: str
    media_type: str
    content: bytes
    export_ids: list[str]
    run_ids: list[str]
    result_count: int
    sectors: list[dict] = field(default_factory=list)
    mapping_mode: str = "native"
    format: str = "xlsx"


def normalize_recipients(emails: list[str]) -> list[str]:
    normalized = list(dict.fromkeys(email.strip().lower() for email in emails))
    if len(normalized) > 100 or any(
        len(email) > 254
        or not re.fullmatch(
            r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", email
        )
        or ".." in email
        for email in normalized
    ):
        raise HTTPException(422, "Укажите до 100 корректных email-адресов без имён и комментариев.")
    return normalized


def get_recipients(db: Session) -> list[str]:
    settings = db.get(ReportRecipients, 1)
    return list(settings.emails) if settings else []


def save_recipients(db: Session, emails: list[str], actor_id: str) -> list[str]:
    normalized = normalize_recipients(emails)
    settings = db.get(ReportRecipients, 1)
    previous = list(settings.emails) if settings else []
    if settings is None:
        settings = ReportRecipients(id=1, emails=normalized, updated_by=actor_id)
        db.add(settings)
    else:
        settings.emails = normalized
        settings.updated_by = actor_id
        settings.updated_at = utcnow()
    if db.bind.dialect.name == "postgresql":
        db.execute(
            text(
                "INSERT INTO audit_event (actor_user_id, action, entity_type, before_data, after_data) "
                "VALUES (:actor, 'report.recipients_updated', 'report_recipients', "
                "CAST(:before AS jsonb), CAST(:after AS jsonb))"
            ),
            {"actor": actor_id, "before": json.dumps(previous), "after": json.dumps(normalized)},
        )
    db.commit()
    return normalized


def build_report_package(
    db: Session,
    *,
    run_ids: list[str],
    actor_user_id: str,
    mapping_mode: MappingMode,
    format: str = "xlsx",
    ip: str | None = None,
    user_agent: str | None = None,
) -> ReportPackage:
    run_ids = list(dict.fromkeys(run_ids))
    if not 1 <= len(run_ids) <= 100:
        raise HTTPException(422, "Выберите от 1 до 100 запусков анализа.")
    # Validate every selected run before creating any of its reports.
    sectors = []
    for run_id in run_ids:
        run, rows = _analysis_rows(db, run_id)
        if not rows:
            raise HTTPException(422, f"В запуске {run_id} нет результатов.")
        measurement_date = run.get("measurement_date")
        times = [row["acquired_at"] for row in rows if row.get("acquired_at")]
        sectors.append(
            {
                "analysis_run_id": run_id,
                "site_code": run.get("site_code"),
                "site_name": run.get("site_name"),
                "sector": run.get("sector"),
                "detector": run.get("detector"),
                "measurement_date": measurement_date.isoformat() if measurement_date else None,
                "measured_from": min(times).isoformat() if times else None,
                "measured_to": max(times).isoformat() if times else None,
                "profile_name": run.get("profile_name"),
                "profile_version": run.get("profile_version"),
                "algorithm_version": run.get("algorithm_version"),
                "result_count": len(rows),
            }
        )
    create_export = create_xlsx_export if format == "xlsx" else create_csv_export
    artifacts = [
        create_export(
            db,
            run_id=run_id,
            actor_user_id=actor_user_id,
            mapping_mode=mapping_mode,
            ip=ip,
            user_agent=user_agent,
        )
        for run_id in run_ids
    ]
    if len(artifacts) == 1:
        filename, content = artifacts[0].filename, artifacts[0].content
        media_type = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if format == "xlsx"
            else "text/csv; charset=utf-8"
        )
        member_names = [filename]
    else:
        buffer = io.BytesIO()
        member_names = []
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for artifact in artifacts:
                stem, extension = artifact.filename.rsplit(".", 1)
                member_name = f"{stem}_{artifact.export_run_id}.{extension}"
                archive.writestr(member_name, artifact.content)
                member_names.append(member_name)
        content = buffer.getvalue()
        filename = f"pgss_{len(artifacts)}_sectors_{datetime.now(UTC):%Y%m%dT%H%M%SZ}.zip"
        media_type = "application/zip"
    for sector, artifact, member_name in zip(sectors, artifacts, member_names, strict=True):
        sector["export_id"] = artifact.export_run_id
        sector["filename"] = member_name
    return ReportPackage(
        filename,
        media_type,
        content,
        [item.export_run_id for item in artifacts],
        run_ids,
        sum(item.result_count for item in artifacts),
        sectors,
        mapping_mode,
        format,
    )


def report_mail_body(passport: dict) -> str:
    mode = {
        "native": "Исходный CPS без подстановки",
        "nonpositive_to_sector_mean": "Legacy: CPS ≤ 0 заменён средним положительных точек сектора",
    }.get(passport["mapping_mode"], passport["mapping_mode"])
    lines = [
        "Отчёты PGSS",
        "",
        "Паспорт отправки",
        f"ID отправки: {passport['delivery_id']}",
        f"Сформировано: {passport['prepared_at']} ({passport['timezone']})",
        f"Отправил: {passport['author_name'] + ' ' if passport['author_name'] else ''}<{passport['author_email']}>",
        f"Получатели: {', '.join(passport['recipients'])}",
        f"Режим выгрузки: {mode}",
        f"Формат отчётов: {passport['format'].upper()}",
        f"Секторов / отчётов: {passport['sector_count']}",
        f"Результатов: {passport['result_count']}",
        f"Вложение: {passport['filename']} ({passport['size_bytes']} байт)",
        "",
        "Состав вложения",
    ]
    for index, sector in enumerate(passport["sectors"], start=1):
        measured = sector.get("measurement_date") or "дата не задана"
        lines.extend(
            [
                (
                    f"{index}. {sector.get('site_name') or 'Объект не указан'} "
                    f"[{sector.get('site_code') or '—'}] / сектор {sector.get('sector') or '—'}"
                ),
                f"   Детектор: {sector.get('detector') or '—'}; дата съёмки: {measured}",
                f"   Период измерений: {sector.get('measured_from') or '—'} — {sector.get('measured_to') or '—'}",
                (
                    f"   Профиль: {sector.get('profile_name') or '—'} (версия {sector.get('profile_version') or '—'}); "
                    f"алгоритм: {sector.get('algorithm_version') or '—'}"
                ),
                f"   Результатов: {sector['result_count']}",
                f"   Файл: {sector['filename']}",
                f"   Запуск: {sector['analysis_run_id']}; выгрузка: {sector['export_id']}",
            ]
        )
    lines.extend(["", f"SHA-256 вложения: {passport['sha256']}"])
    return "\n".join(lines) + "\n"


def deliver_report(
    db: Session, settings, *, package: ReportPackage, recipients: list[str], actor_id: str
) -> dict:
    recipients = normalize_recipients(recipients)
    if not recipients or not set(recipients).issubset(get_recipients(db)):
        raise HTTPException(422, "Выберите получателей из сохранённого списка.")
    # Leave headroom for base64 expansion and MIME headers at the mail server.
    if len(package.content) > 18 * 1024 * 1024:
        raise HTTPException(422, "Вложение превышает 18 МБ. Отправьте меньше секторов за один раз.")
    actor = db.get(AppUser, actor_id)
    prepared_at = datetime.now(UTC)
    delivery_id = str(uuid4())
    passport = {
        "version": 1,
        "delivery_id": delivery_id,
        "prepared_at": prepared_at.astimezone(ZoneInfo("Asia/Qyzylorda")).isoformat(
            timespec="seconds"
        ),
        "timezone": "Asia/Qyzylorda",
        "author_email": actor.email,
        "author_name": actor.display_name,
        "recipients": recipients,
        "mapping_mode": package.mapping_mode,
        "format": package.format,
        "filename": package.filename,
        "size_bytes": len(package.content),
        "sha256": hashlib.sha256(package.content).hexdigest(),
        "sector_count": len(package.run_ids),
        "result_count": package.result_count,
        "sectors": package.sectors,
    }
    delivery = ReportDelivery(
        id=delivery_id,
        created_at=prepared_at,
        created_by=actor_id,
        recipients=recipients,
        export_ids=package.export_ids,
        run_ids=package.run_ids,
        filename=package.filename,
        sha256=passport["sha256"],
        status="pending",
        passport=passport,
    )
    db.add(delivery)
    db.commit()
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = ", ".join(recipients)
    message["Subject"] = f"PGSS: отчёты по секторам ({len(package.run_ids)})"
    message["Message-ID"] = f"<pgss-report-{delivery.id}@{settings.email_domain}>"
    message.set_content(report_mail_body(passport))
    maintype, subtype = package.media_type.split(";", 1)[0].split("/", 1)
    message.add_attachment(
        package.content, maintype=maintype, subtype=subtype, filename=package.filename
    )
    try:
        cls = smtplib.SMTP_SSL if settings.smtp_ssl else smtplib.SMTP
        options = {"context": ssl.create_default_context()} if settings.smtp_ssl else {}
        with cls(settings.smtp_host, settings.smtp_port, timeout=30, **options) as smtp:
            if settings.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            refused = smtp.send_message(message) or {}
        delivery.status = "partial" if refused else "sent"
        delivery.error = "SMTP отклонил адреса: " + ", ".join(refused) if refused else None
    except (OSError, smtplib.SMTPException):
        delivery.status = "failed"
        delivery.error = (
            "Не получено подтверждение SMTP. Проверьте сервер и историю перед повторной отправкой."
        )
    delivery.completed_at = utcnow()
    db.commit()
    return {
        "id": delivery.id,
        "status": delivery.status,
        "error": delivery.error,
        "filename": delivery.filename,
        "recipients": recipients,
    }


def list_deliveries(db: Session) -> list[dict]:
    rows = db.execute(
        select(ReportDelivery, AppUser.email)
        .join(AppUser, AppUser.id == ReportDelivery.created_by)
        .order_by(ReportDelivery.created_at.desc())
        .limit(100)
    )
    return [
        {
            "id": item.id,
            "created_at": item.created_at,
            "created_by": (item.passport or {}).get("author_email") or email,
            "recipients": item.recipients,
            "run_ids": item.run_ids,
            "export_ids": item.export_ids,
            "status": item.status,
            "filename": item.filename,
            "error": item.error,
            "passport": item.passport,
        }
        for item, email in rows
    ]
