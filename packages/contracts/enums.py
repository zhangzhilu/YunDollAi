"""核心枚举（《数字人女友项目V1.0》§11.1）。

字符串枚举与数据库、API、前端 TypeScript 类型一一对应，禁止私自改名。
"""

from __future__ import annotations

from enum import StrEnum


class AssetKind(StrEnum):
    APPEARANCE = "appearance"
    VOICE = "voice"


class AssetSourceType(StrEnum):
    SYSTEM_DEFAULT = "SYSTEM_DEFAULT"
    SYSTEM_PRESET = "SYSTEM_PRESET"
    USER_CUSTOM = "USER_CUSTOM"
    USER_CLONE = "USER_CLONE"
    USER_DESIGN = "USER_DESIGN"


class AssetStatus(StrEnum):
    DRAFT = "DRAFT"
    VALIDATING = "VALIDATING"
    NORMALIZING = "NORMALIZING"
    PROVISIONING = "PROVISIONING"
    PROCESSING = "PROCESSING"
    PREVIEW_READY = "PREVIEW_READY"
    READY = "READY"
    FAILED = "FAILED"
    UNPUBLISHED = "UNPUBLISHED"
    DELETE_PENDING = "DELETE_PENDING"
    DELETED = "DELETED"


class Visibility(StrEnum):
    PUBLIC = "PUBLIC"
    PRIVATE = "PRIVATE"
    ADMIN_ONLY = "ADMIN_ONLY"


class SessionState(StrEnum):
    OFFLINE = "OFFLINE"
    WARMING_UP = "WARMING_UP"
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    ACKNOWLEDGING = "ACKNOWLEDGING"
    PREPARING = "PREPARING"
    READY = "READY"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    ERROR = "ERROR"


class Emotion(StrEnum):
    """第一版固定情绪集合（§7.5）。"""

    NEUTRAL = "neutral"
    GENTLE = "gentle"
    HAPPY = "happy"
    SHY = "shy"
    CONCERNED = "concerned"
    SAD = "sad"
    SURPRISED = "surprised"
    PLAYFUL = "playful"


class ApplyMode(StrEnum):
    NOW = "NOW"
    NEXT_SESSION = "NEXT_SESSION"


class JobType(StrEnum):
    TTS = "tts"
    LIVEACT = "liveact"
    MUX = "mux"
    VALIDATE = "validate"
    PREVIEW = "preview"
    PROVISIONING = "provisioning"
    VOICE_CLONE = "voice_clone"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    FAILED = "failed"


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


#: 资产处理中状态（不可被选择）
PROCESSING_STATUSES: frozenset[AssetStatus] = frozenset(
    {
        AssetStatus.DRAFT,
        AssetStatus.VALIDATING,
        AssetStatus.NORMALIZING,
        AssetStatus.PROVISIONING,
        AssetStatus.PROCESSING,
        AssetStatus.PREVIEW_READY,
    }
)

#: 允许被选择/激活的唯一状态
SELECTABLE_STATUS = AssetStatus.READY

#: 允许前端状态机使用的反馈素材类型
FEEDBACK_STATE_KINDS: tuple[str, ...] = ("idle", "listening", "acknowledging", "error_fallback")
