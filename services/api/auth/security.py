"""认证：Argon2 密码哈希 + JWT（短期 access + refresh，§13.5）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from packages.config.settings import get_settings

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def _encode(payload: dict[str, Any], ttl_seconds: int) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {**payload, "iat": now, "exp": now + timedelta(seconds=ttl_seconds)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def create_access_token(user_id: str, role: str) -> tuple[str, int]:
    settings = get_settings()
    ttl = settings.jwt_access_ttl_seconds
    return _encode({"sub": user_id, "role": role, "typ": "access"}, ttl), ttl


def create_refresh_token(user_id: str) -> str:
    return _encode({"sub": user_id, "typ": "refresh"}, get_settings().jwt_refresh_ttl_seconds)


def decode_token(token: str, expected_type: str = "access") -> dict[str, Any]:
    payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    if payload.get("typ") != expected_type:
        raise jwt.InvalidTokenError(f"token 类型错误: 期望 {expected_type}")
    return payload
