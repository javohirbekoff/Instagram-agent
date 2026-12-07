"""User management. Super admin only. The super admin account itself can never be changed here."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Csrf, DbDep, SessionStoreDep, SuperAdmin, client_ip
from app.core.errors import AccessDenied, Conflict, NotFound
from app.models import User
from app.schemas.users import InviteUserIn, UpdateUserIn, UserList, UserOut
from app.services.audit import record_audit

router = APIRouter(prefix="/admin", tags=["admin"])


async def _get_editable(db: DbDep, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    if user.role == "super_admin":
        raise AccessDenied("The super admin account cannot be modified")
    return user


@router.get("/users", response_model=UserList)
async def list_users(_: SuperAdmin, db: DbDep) -> UserList:
    rows = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
    total = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    return UserList(items=[UserOut.model_validate(u) for u in rows], total=total)


@router.post("/users", response_model=UserOut, status_code=201, dependencies=[Csrf])
async def invite_user(body: InviteUserIn, actor: SuperAdmin, db: DbDep, request: Request) -> UserOut:
    user = User(email=body.email, role=body.role, invited_by_user_id=actor.id)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise Conflict("A user with this email already exists") from exc
    record_audit(
        db, "user_invited", actor_user_id=actor.id, ip=client_ip(request),
        data={"email": body.email, "role": body.role},
    )
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}", response_model=UserOut, dependencies=[Csrf])
async def update_user(
    user_id: uuid.UUID, body: UpdateUserIn, actor: SuperAdmin, db: DbDep,
    store: SessionStoreDep, request: Request,
) -> UserOut:
    user = await _get_editable(db, user_id)
    changes: dict[str, object] = {}
    if body.role is not None and body.role != user.role:
        changes["role"] = [user.role, body.role]
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        changes["is_active"] = [user.is_active, body.is_active]
        user.is_active = body.is_active
    record_audit(db, "user_updated", actor_user_id=actor.id, ip=client_ip(request),
                 data={"user_id": str(user.id), "changes": changes})
    await db.commit()
    if changes:
        await store.delete_all_for_user(str(user.id))  # force re-login with new rights
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.delete("/users/{user_id}", status_code=204, dependencies=[Csrf])
async def deactivate_user(
    user_id: uuid.UUID, actor: SuperAdmin, db: DbDep, store: SessionStoreDep, request: Request
) -> Response:
    user = await _get_editable(db, user_id)
    user.is_active = False
    record_audit(db, "user_deactivated", actor_user_id=actor.id, ip=client_ip(request),
                 data={"user_id": str(user.id)})
    await db.commit()
    await store.delete_all_for_user(str(user.id))
    return Response(status_code=204)
