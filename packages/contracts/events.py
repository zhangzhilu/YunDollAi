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
    # 2026-08-01 加细分字段：tts_first_byte / tts_queue / flashhead_queue / mux_validate
    # 用户报"视频断断续续、延迟大"——加这些字段才能定位瓶颈
    vad_ms: float | None = None  # VAD 停话判定窗
    stt_ms: float | None = None  # 停话→最终转写
    llm_ms: float | None = None  # 转写→本段文本就绪
    tts_ms: float | None = None  # TTS 全程（HTTP req→wav 落盘）
    tts_first_byte_ms: float | None = None  # TTS 首字节延迟（HTTP req→第一字节）
    tts_queue_ms: float | None = None  # TTS 排队/服务处理（first_byte - 网络时延估算）
    # 2026-08-01 拓扑反转：主路径 SoulX-FlashHead Lite；`liveact_ms` 镜像同值保留 30 天回退
    flashhead_ms: float | None = None  # FlashHead Lite 全链路（不含 RIFE）
    flashhead_queue_ms: float | None = None  # FlashHead 锁/排队等待（POST→worker 接收）
    flashhead_run_ms: float | None = None  # FlashHead 实际推理（worker 接收→完成）
    liveact_ms: float | None = None  # @deprecated LiveAct 镜像同值
    rife_ms: float | None = None  # @deprecated MVP 不启用 RIFE
    encode_ms: float | None = None  # mux + ffprobe 校验
    mux_ms: float | None = None  # 单独 mux（ffmpeg wav+mp4→mp4）
    validate_ms: float | None = None  # 单独 ffprobe 校验
    e2e_ready_ms: float | None = None  # E2E：停话→本段 ready 发出
    error: str | None = None  # 非 None = 本段失败原因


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
