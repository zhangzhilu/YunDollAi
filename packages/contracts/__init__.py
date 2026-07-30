"""共享契约包：枚举、事件、API schema、错误码。

前后端、资产处理与各服务之间只通过本包定义的契约通信。
"""

from packages.contracts.enums import (
    ApplyMode,
    AssetKind,
    AssetSourceType,
    AssetStatus,
    Emotion,
    JobStatus,
    JobType,
    SessionState,
    Visibility,
)
from packages.contracts.errors import AppError, ErrorCode

__all__ = [
    "AppError",
    "ApplyMode",
    "AssetKind",
    "AssetSourceType",
    "AssetStatus",
    "Emotion",
    "ErrorCode",
    "JobStatus",
    "JobType",
    "SessionState",
    "Visibility",
]
