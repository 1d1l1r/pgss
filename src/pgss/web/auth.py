from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from fastapi import HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pgss.web.models import AppUser, EmailLoginCode, RateBucket, UserSession


COOKIE = "pgss_session"
SESSION_SECONDS = 30 * 86400
CODE_SECONDS = 600


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """Normalize SQLite's timezone-naive DateTime values for portable tests."""

    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def digest(secret: str, value: str) -> bytes:
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).digest()


def email_for(username: str, domain: str = "nnc.kz") -> str:
    username = username.strip().casefold()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9._+\-]{0,62}[a-z0-9])?", username) or ".." in username:
        raise HTTPException(422, f"Введите имя почтового ящика без @{domain}.")
    return f"{username}@{domain}"


def lock(db: Session, key: str) -> None:
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        value = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": value})


def limit(db: Session, key: str, maximum: int, period_seconds: int) -> None:
    lock(db, "rate:" + key)
    now = now_utc()
    bucket = db.get(RateBucket, key)
    if bucket is None:
        db.add(RateBucket(key=key, started_at=now, count=1))
    elif as_utc(bucket.started_at) + timedelta(seconds=period_seconds) <= now:
        bucket.started_at, bucket.count = now, 1
    elif bucket.count >= maximum:
        raise HTTPException(429, "Слишком много попыток. Попробуйте позже.")
    else:
        bucket.count += 1
    db.flush()


def send_mail(settings, email: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Код входа в PGSS"
    message["From"] = settings.smtp_from
    message["To"] = email
    message.set_content(
        "Ваш код входа в PGSS: "
        f"{code}\n\nКод действует 10 минут и может быть использован один раз."
        "\nЕсли вы не запрашивали вход, проигнорируйте письмо."
    )
    cls = smtplib.SMTP_SSL if settings.smtp_ssl else smtplib.SMTP
    options = {"context": ssl.create_default_context()} if settings.smtp_ssl else {}
    with cls(settings.smtp_host, settings.smtp_port, timeout=15, **options) as smtp:
        if settings.smtp_starttls:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(message)


def request_code(db: Session, settings, username: str, ip: str) -> dict[str, object]:
    email = email_for(username, settings.email_domain)
    limit(db, "sendip:" + digest(settings.secret, ip).hex(), 20, 600)
    limit(db, "sendemail:" + digest(settings.secret, email).hex(), 5, 3600)
    lock(db, "login:" + email)
    now = now_utc()
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    if user and not user.is_active:
        raise HTTPException(403, "Доступ к PGSS отключён.")
    row = db.scalar(select(EmailLoginCode).where(EmailLoginCode.email == email))
    if row and (now - as_utc(row.requested_at)).total_seconds() < 60:
        raise HTTPException(429, "Повторный код можно запросить через минуту.")

    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = digest(settings.secret, email + ":" + code)
    if row:
        row.code_hash = code_hash
        row.expires_at = now + timedelta(seconds=CODE_SECONDS)
        row.requested_at = now
        row.attempts = 0
        row.consumed_at = None
    else:
        db.add(
            EmailLoginCode(
                email=email,
                code_hash=code_hash,
                expires_at=now + timedelta(seconds=CODE_SECONDS),
                requested_at=now,
            )
        )
    try:
        send_mail(settings, email, code)
    except (OSError, smtplib.SMTPException):
        db.rollback()
        raise HTTPException(503, "Письмо не отправлено. Проверьте настройки почтового сервера.")
    db.commit()
    return {"email": email, "expires_in": CODE_SECONDS, "resend_after": 60}


def verify_code(db: Session, settings, username: str, code: str, ip: str):
    email = email_for(username, settings.email_domain)
    limit(db, "verifyip:" + digest(settings.secret, ip).hex(), 50, 600)
    lock(db, "login:" + email)
    now = now_utc()
    row = db.scalar(select(EmailLoginCode).where(EmailLoginCode.email == email))
    if row is None or as_utc(row.expires_at) <= now or row.attempts >= 5 or row.consumed_at:
        db.commit()
        raise HTTPException(400, "Код недействителен или истёк. Запросите новый.")
    row.attempts += 1
    if not hmac.compare_digest(row.code_hash, digest(settings.secret, email + ":" + code)):
        db.commit()
        raise HTTPException(400, "Неверный код.")

    user = db.scalar(select(AppUser).where(AppUser.email == email))
    if user is None:
        role = "admin" if email in settings.bootstrap_admin_emails else "viewer"
        user = AppUser(email=email, role=role)
        db.add(user)
        db.flush()
    if not user.is_active:
        raise HTTPException(403, "Доступ к PGSS отключён.")
    user.last_login_at = now
    db.delete(row)
    token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    session = UserSession(
        token_hash=digest(settings.secret, token),
        user_id=user.id,
        csrf_token=csrf,
        expires_at=now + timedelta(seconds=SESSION_SECONDS),
    )
    db.add(session)
    db.commit()
    return user, session, token


def current(db: Session, request: Request, settings):
    token = request.cookies.get(COOKIE)
    token_hash = digest(settings.secret, token) if token else None
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash)) if token_hash else None
    now = now_utc()
    if not session or as_utc(session.expires_at) <= now or session.revoked_at:
        raise HTTPException(401, "Войдите в PGSS.")
    user = db.get(AppUser, session.user_id)
    if not user or not user.is_active:
        raise HTTPException(401, "Сессия завершена.")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        csrf = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(csrf, session.csrf_token):
            raise HTTPException(403, "Обновите страницу и повторите действие.")
    return user, session
