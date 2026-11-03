"""Per-section access, legacy-role compatibility and administrator audit."""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from pgss.web import auth
from pgss.web.models import (
    AppUser,
    EmailLoginCode,
    UserAccessChange,
    UserSectionAccess,
    UserSession,
    utcnow,
)

Section = Literal["spectra", "chartmap", "roseplot"]
Level = Literal["none", "read", "manage"]
LABELS = {"spectra": "ПГСС (Спектры)", "chartmap": "ГК (Скважины)", "roseplot": "ГК (По углам)"}


class SectionsInput(BaseModel):
    spectra: Level = "read"
    chartmap: Level = "read"
    roseplot: Level = "read"


class UserInput(BaseModel):
    display_name: str = Field(default="", max_length=254)
    is_active: bool = True
    is_admin: bool = False
    sections: SectionsInput = Field(default_factory=SectionsInput)
    revision: int = Field(default=0, ge=0)


class NewUserInput(UserInput):
    username: str = Field(min_length=1, max_length=254)


def permissions(db, user):
    row = db.get(UserSectionAccess, user.id)
    legacy = row is None
    admin = user.role == "admin" and user.is_active
    if admin:
        levels = dict.fromkeys(LABELS, "manage")
    elif not user.is_active:
        levels = dict.fromkeys(LABELS, "none")
    elif row:
        levels = {key: row.sections.get(key, "none") for key in LABELS}
    else:
        levels = {
            "spectra": "manage" if user.role in {"operator", "analyst", "gis"} else "read",
            "chartmap": "manage" if user.role in {"analyst", "gis"} else "read",
            "roseplot": "manage" if user.role in {"analyst", "gis"} else "read",
        }
    caps = {
        key: {"view": levels[key] in {"read", "manage"}, "manage": levels[key] == "manage"}
        for key in LABELS
    }
    for operation, roles in {
        "import": {"operator"},
        "analyze": {"analyst"},
        "export": {"analyst", "gis"},
    }.items():
        caps["spectra"][operation] = bool(
            admin
            or user.is_active
            and (user.role in roles if legacy else levels["spectra"] == "manage")
        )
    return {
        "is_admin": admin,
        "sections": levels,
        "capabilities": caps,
        "access_revision": row.revision if row else 0,
        "legacy_access": legacy,
    }


def require(db, user, section, *, write=False, operation=None):
    caps = permissions(db, user)["capabilities"][section]
    if not caps.get(operation or ("manage" if write else "view"), False):
        raise HTTPException(
            403,
            f"Нет прав на {'управление' if write or operation else 'просмотр'} раздела «{LABELS[section]}».",
        )


def user_payload(db, user):
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name or "",
        "role": user.role,
        "is_active": user.is_active,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        **permissions(db, user),
    }


def list_users(db, page, size, search):
    query = select(AppUser)
    if search.strip():
        query = query.where(
            func.lower(AppUser.email).contains(search.strip().lower(), autoescape=True)
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    users = db.scalars(query.order_by(AppUser.email).offset((page - 1) * size).limit(size)).all()
    return {"items": [user_payload(db, user) for user in users], "total": total}


def save_user(db, actor_id, body: UserInput, *, user_id=None, domain="nnc.kz"):
    auth.lock(db, "admin-access")
    actor = db.get(AppUser, actor_id, populate_existing=True)
    if not actor or not actor.is_active or actor.role != "admin":
        raise HTTPException(403, "Управление пользователями доступно администратору.")
    if user_id:
        user = db.get(AppUser, str(user_id), populate_existing=True)
        if user is None:
            raise HTTPException(404, "Пользователь не найден.")
    else:
        username = body.username.strip().casefold()
        if username.endswith("@" + domain.casefold()):
            username = username[: -(len(domain) + 1)]
        email = auth.email_for(username, domain)
        if db.scalar(select(AppUser.id).where(AppUser.email == email)):
            raise HTTPException(409, "Пользователь уже существует. Найдите его в списке.")
        user = AppUser(email=email, role="viewer")
        db.add(user)
        db.flush()
    row = db.get(UserSectionAccess, user.id)
    if body.revision != (row.revision if row else 0):
        raise HTTPException(409, "Права уже изменены. Обновите список пользователей.")
    before = user_payload(db, user) if user_id else None
    if user.id == actor_id and not body.is_active:
        raise HTTPException(422, "Нельзя отключить собственную учётную запись.")
    if user.role == "admin" and user.is_active and (not body.is_admin or not body.is_active):
        others = db.scalar(
            select(func.count())
            .select_from(AppUser)
            .where(AppUser.id != user.id, AppUser.role == "admin", AppUser.is_active.is_(True))
        )
        if not others:
            raise HTTPException(
                422, "В системе должен остаться хотя бы один активный администратор."
            )
    user.display_name = body.display_name.strip() or None
    user.is_active = body.is_active
    user.role = "admin" if body.is_admin else ("viewer" if user.role == "admin" else user.role)
    if row:
        row.sections, row.revision, row.updated_by, row.updated_at = (
            body.sections.model_dump(),
            row.revision + 1,
            actor_id,
            utcnow(),
        )
    else:
        db.add(
            UserSectionAccess(
                user_id=user.id,
                sections=body.sections.model_dump(),
                revision=1,
                updated_by=actor_id,
            )
        )
    if not user.is_active:
        db.execute(delete(EmailLoginCode).where(EmailLoginCode.email == user.email))
        db.execute(
            update(UserSession)
            .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
    db.flush()
    after = user_payload(db, user)
    db.add(
        UserAccessChange(actor_id=actor_id, user_id=user.id, before_data=before, after_data=after)
    )
    db.commit()
    return after


def list_changes(db, page, size):
    records = db.scalars(
        select(UserAccessChange)
        .order_by(UserAccessChange.created_at.desc(), UserAccessChange.id)
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return {
        "total": db.scalar(select(func.count()).select_from(UserAccessChange)),
        "items": [
            {
                "id": item.id,
                "actor": db.get(AppUser, item.actor_id).email,
                "user": db.get(AppUser, item.user_id).email,
                "before": item.before_data,
                "after": item.after_data,
                "created_at": item.created_at.isoformat(),
            }
            for item in records
        ],
    }
