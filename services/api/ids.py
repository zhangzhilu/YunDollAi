"""ID 生成：全库统一带前缀的可读 ID。"""

from __future__ import annotations

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def user_id() -> str:
    return new_id("user")


def appearance_id() -> str:
    return new_id("appearance")


def voice_id() -> str:
    return new_id("voice")


def profile_id() -> str:
    return new_id("profile")


def session_id() -> str:
    return new_id("session")


def turn_id(seq: int) -> str:
    return f"turn_{seq:03d}"


def generation_id(seq: int, segment: int) -> str:
    return f"generation_{seq:03d}_{segment:02d}"


def job_id() -> str:
    return new_id("job")


def media_id() -> str:
    return new_id("media")


def audit_id() -> str:
    return new_id("audit")
