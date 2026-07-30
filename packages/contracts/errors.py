"""统一错误码与业务异常。

API 层把 AppError 序列化为 {"error": {"code", "message", "detail"}}；
结构化错误码是产品契约（《数字人女友项目V1.0》§5.6、§11），禁止返回裸异常。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    # 通用
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL = "INTERNAL"
    VALIDATION = "VALIDATION"

    # 资产
    ASSET_NOT_READY = "ASSET_NOT_READY"
    ASSET_NOT_VISIBLE = "ASSET_NOT_VISIBLE"
    ASSET_UNPUBLISHED = "ASSET_UNPUBLISHED"
    ASSET_LIMIT_EXCEEDED = "ASSET_LIMIT_EXCEEDED"
    SYSTEM_ASSET_IMMUTABLE = "SYSTEM_ASSET_IMMUTABLE"
    DEFAULT_ASSET_NOT_READY = "DEFAULT_ASSET_NOT_READY"

    # 自定义照片（§5.6）
    NO_FACE = "NO_FACE"
    MULTIPLE_FACES = "MULTIPLE_FACES"
    FACE_TOO_SMALL = "FACE_TOO_SMALL"
    POSE_TOO_LARGE = "POSE_TOO_LARGE"
    IMAGE_TOO_DARK = "IMAGE_TOO_DARK"
    IMAGE_TOO_BLURRY = "IMAGE_TOO_BLURRY"
    FACE_OCCLUDED = "FACE_OCCLUDED"
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    RIGHTS_NOT_CONFIRMED = "RIGHTS_NOT_CONFIRMED"
    PREVIEW_GENERATION_FAILED = "PREVIEW_GENERATION_FAILED"

    # 声音
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    CHALLENGE_MISMATCH = "CHALLENGE_MISMATCH"
    AUDIO_QUALITY_REJECTED = "AUDIO_QUALITY_REJECTED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_CAPABILITY_UNSUPPORTED = "PROVIDER_CAPABILITY_UNSUPPORTED"
    VOICE_DELETE_REMOTE_FAILED = "VOICE_DELETE_REMOTE_FAILED"

    # 会话 / 生成
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_STATE_INVALID = "SESSION_STATE_INVALID"
    GENERATION_CANCELLED = "GENERATION_CANCELLED"
    GENERATION_TIMEOUT = "GENERATION_TIMEOUT"
    GPU_BUSY = "GPU_BUSY"
    MEDIA_VALIDATION_FAILED = "MEDIA_VALIDATION_FAILED"


#: 面向用户的默认中文提示（§5.6 表格）
DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.NO_FACE: "请上传正面、清晰、光线充足的人像照片",
    ErrorCode.MULTIPLE_FACES: "请只保留一个人物",
    ErrorCode.FACE_TOO_SMALL: "请上传胸部以上近景照片",
    ErrorCode.POSE_TOO_LARGE: "请使用正脸或轻微侧脸",
    ErrorCode.IMAGE_TOO_DARK: "请更换光线更均匀的照片",
    ErrorCode.IMAGE_TOO_BLURRY: "请上传更高清照片",
    ErrorCode.FACE_OCCLUDED: "移除口罩、手、墨镜或遮挡头发",
    ErrorCode.UNSUPPORTED_FORMAT: "请使用 JPG、PNG 或 WebP",
    ErrorCode.FILE_TOO_LARGE: "请压缩至 20MB 以内",
    ErrorCode.RIGHTS_NOT_CONFIRMED: "请确认拥有图片和数字人生成使用权",
    ErrorCode.PREVIEW_GENERATION_FAILED: "当前角色不受影响，请重试或更换照片",
}


class AppError(Exception):
    """业务异常：携带稳定错误码与用户可读信息。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        *,
        detail: dict[str, Any] | None = None,
        http_status: int = 400,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES.get(code, code.value)
        self.detail = detail or {}
        self.http_status = http_status
        super().__init__(f"{code.value}: {self.message}")

    def to_payload(self) -> dict[str, Any]:
        return {"error": {"code": self.code.value, "message": self.message, "detail": self.detail}}
