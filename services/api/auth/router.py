"""认证路由：注册 / 登录 / 刷新 / 登出（§11.3）。

首次登录：无 CharacterProfile 时自动绑定系统默认角色（§2.3）。
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.api import LoginRequest, RefreshRequest, RegisterRequest, TokenPair
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import ids, models
from services.api.auth import security
from services.api.profiles import service as profiles

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip_digest(request: Request) -> str:
    client = request.client.host if request.client else ""
    return hashlib.sha256(client.encode()).hexdigest()[:16]


async def _audit(session: AsyncSession, actor: str, action: str, object_id: str, ip_digest: str) -> None:
    session.add(
        models.AuditLog(
            id=ids.audit_id(),
            actor_id=actor,
            action=action,
            object_type="user",
            object_id=object_id,
            ip_digest=ip_digest,
        )
    )


@router.post("/register", response_model=TokenPair, status_code=201)
async def register(
    body: RegisterRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> TokenPair:
    exists = await session.execute(select(models.User.id).where(models.User.username == body.username))
    if exists.scalar_one_or_none() is not None:
        raise AppError(ErrorCode.CONFLICT, "用户名已存在", http_status=409)
    user = models.User(
        id=ids.user_id(),
        username=body.username,
        password_hash=security.hash_password(body.password),
    )
    # 第一个注册用户自动成为管理员（个人部署场景）
    any_user = await session.execute(select(models.User.id).limit(1))
    if any_user.scalar_one_or_none() is None:
        user.role = "admin"
    session.add(user)
    await session.flush()
    await profiles.get_or_create_profile(session, user)  # 首次即绑定默认角色
    await _audit(session, user.id, "register", user.id, _ip_digest(request))

    access, ttl = security.create_access_token(user.id, user.role)
    refresh = security.create_refresh_token(user.id)
    return TokenPair(access_token=access, refresh_token=refresh, expires_in=ttl)


@router.post("/login", response_model=TokenPair)
async def login(
    body: LoginRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> TokenPair:
    stmt = select(models.User).where(models.User.username == body.username)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None or not security.verify_password(user.password_hash, body.password):
        raise AppError(ErrorCode.UNAUTHORIZED, "用户名或密码错误", http_status=401)
    await profiles.get_or_create_profile(session, user)
    await _audit(session, user.id, "login", user.id, _ip_digest(request))

    access, ttl = security.create_access_token(user.id, user.role)
    refresh = security.create_refresh_token(user.id)
    return TokenPair(access_token=access, refresh_token=refresh, expires_in=ttl)


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshRequest, session: AsyncSession = Depends(get_session)) -> TokenPair:
    import jwt as pyjwt

    try:
        payload = security.decode_token(body.refresh_token, "refresh")
    except pyjwt.PyJWTError as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "刷新令牌无效", http_status=401) from exc
    user = await session.get(models.User, payload["sub"])
    if user is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "用户不存在", http_status=401)
    access, ttl = security.create_access_token(user.id, user.role)
    new_refresh = security.create_refresh_token(user.id)
    return TokenPair(access_token=access, refresh_token=new_refresh, expires_in=ttl)


@router.post("/logout", status_code=204)
async def logout() -> None:
    """MVP：无状态 JWT，登出由前端丢弃令牌；后续可加吊销列表。"""
