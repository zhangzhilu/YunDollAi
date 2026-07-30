"""WebSocket 事件契约（《数字人女友项目V1.0》§11.4）。

所有下行事件携带可辨识的 type 字段；上行控制消息在同一连接上复用。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from packages.contracts.enums import AssetKind, Emotion, SessionState


class WsEventBase(BaseModel):
    type: str


class StateChanged(WsEventBase):
    type: Literal["state.changed"] = "state.changed"
    state: SessionState
    turn_id: str | None = None


class SessionProfileSnapshot(WsEventBase):
    type: Literal["session.profile.snapshot"] = "session.profile.snapshot"
    appearance_asset_id: str
    voice_asset_id: str


class TranscriptUserPartial(WsEventBase):
    type: Literal["transcript.user.partial"] = "transcript.user.partial"
    text: str


class TranscriptUserFinal(WsEventBase):
    type: Literal["transcript.user.final"] = "transcript.user.final"
    text: str


class TranscriptAssistant(WsEventBase):
    type: Literal["transcript.assistant"] = "transcript.assistant"
    text: str
    emotion: Emotion = Emotion.NEUTRAL


class ResponseVideoReady(WsEventBase):
    type: Literal["response.video.ready"] = "response.video.ready"
    generation_id: str
    turn_id: str
    url: str
    duration_ms: int
    emotion: Emotion = Emotion.NEUTRAL


class AssetProcessingProgress(WsEventBase):
    type: Literal["asset.processing.progress"] = "asset.processing.progress"
    asset_type: AssetKind
    asset_id: str
    state: str
    progress: int = Field(ge=0, le=100)


class ResponseCancelled(WsEventBase):
    type: Literal["response.cancelled"] = "response.cancelled"
    generation_id: str


class AssetFallback(WsEventBase):
    """资产回退必须显式通知前端，禁止静默换声/换脸。"""

    type: Literal["asset.fallback"] = "asset.fallback"
    asset_type: AssetKind
    from_asset_id: str
    to_asset_id: str
    reason: str


class ErrorEvent(WsEventBase):
    type: Literal["error"] = "error"
    code: str
    message: str


#: 服务端下行事件的判别联合（pydantic 按 type 字段解析）
ServerEvent = Annotated[
    StateChanged
    | SessionProfileSnapshot
    | TranscriptUserPartial
    | TranscriptUserFinal
    | TranscriptAssistant
    | ResponseVideoReady
    | AssetProcessingProgress
    | ResponseCancelled
    | AssetFallback
    | ErrorEvent,
    Field(discriminator="type"),
]


class InputCancel(BaseModel):
    """浏览器上行控制：打断当前回答。"""

    type: Literal["input.cancel"] = "input.cancel"
