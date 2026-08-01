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


class TurnTimings(WsEventBase):
    """分段时延分解（§15.2，DEBUG 瀑布图数据源）。各字段毫秒；None = 未采集。

    服务端钟测量 VAD→…→Encode；Network/Browser 由前端 canplay 时补测。
    """

    type: Literal["turn.timings"] = "turn.timings"
    turn_id: str
    generation_id: str
    segment_index: int
    vad_ms: float | None = None  # VAD 停话判定窗（声学停话→判定触发）
    stt_ms: float | None = None  # 停话→最终转写
    llm_ms: float | None = None  # 转写→本段文本就绪（段1=首token路径；后续段=分段等待）
    tts_ms: float | None = None
    # 2026-08-01 拓扑反转：主路径 SoulX-FlashHead Lite；`liveact_ms` 字段保留为旧 LiveAct 双卡路径的镜像值，30 天回退窗口
    flashhead_ms: float | None = None  # FlashHead Lite 全链路（不含 RIFE）
    liveact_ms: float | None = None  # @deprecated LiveAct 全链路（含 RIFE）；与 flashhead_ms 镜像同值
    rife_ms: float | None = None  # @deprecated MVP 不启用 RIFE
    encode_ms: float | None = None  # mux + ffprobe 校验
    e2e_ready_ms: float | None = None  # E2E：停话→本段 ready 发出
    error: str | None = None  # 非 None = 本段失败原因：失败轮次也必发（故障时瀑布正是排障现场）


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
    | TurnTimings
    | AssetFallback
    | ErrorEvent,
    Field(discriminator="type"),
]


class InputCancel(BaseModel):
    """浏览器上行控制：打断当前回答。"""

    type: Literal["input.cancel"] = "input.cancel"
