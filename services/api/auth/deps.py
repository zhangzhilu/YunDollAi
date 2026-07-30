"""FastAPI 认证依赖：从 Bearer Token 解析当前用户。"""

from __future__ import annotations

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import UserRole
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import models
from services.api.auth import security

_bearer = HTTPBearer(auto_error=False)


def _extract_token(request: Request, credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is not None:
        return credentials.credentials
    # WebSocket 无法自定义 Header，允许 query 参数 token（仅 WSS 握手）
    token = request.query_params.get("token")
    if token:
        return token
    raise AppError(ErrorCode.UNAUTHORIZED, "缺少认证凭据", http_status=401)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> models.User:
    token = _extract_token(request, credentials)
    try:
        payload = security.decode_token(token, "access")
    except jwt.PyJWTError as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "认证失败或令牌已过期", http_status=401) from exc
    user = await session.get(models.User, payload["sub"])
    if user is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "用户不存在", http_status=401)
    return user


async def get_admin_user(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != UserRole.ADMIN.value:
        raise AppError(ErrorCode.FORBIDDEN, "需要管理员权限", http_status=403)
    return user
