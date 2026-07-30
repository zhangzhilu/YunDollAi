"""REST API 请求/响应 schema（《数字人女友项目V1.0》§11.2-11.3）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from packages.contracts.enums import (
    ApplyMode,
    AssetSourceType,
    AssetStatus,
    Emotion,
    SessionState,
    Visibility,
)

# ---- 认证 ----


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    refresh_token: str


# ---- 资产目录 ----


class AppearanceSummary(BaseModel):
    appearance_asset_id: str
    name: str
    source_type: AssetSourceType
    status: AssetStatus
    visibility: Visibility
    version: int
    is_default: bool = False
    thumbnail_url: str | None = None
    preview_url: str | None = None


class VoiceSummary(BaseModel):
    voice_asset_id: str
    name: str
    source_type: AssetSourceType
    status: AssetStatus
    visibility: Visibility
    version: int
    is_default: bool = False
    provider: str | None = None
    language: str = "zh-CN"
    tags: list[str] = []
    preview_url: str | None = None


class AppearanceDetail(AppearanceSummary):
    state_media: dict[str, str] = {}  # idle/listening/... -> URL
    error_code: str | None = None
    progress: int | None = None


class VoiceDetail(VoiceSummary):
    provider_voice_id: str | None = None
    sample_urls: list[str] = []
    error_code: str | None = None


class CatalogDefaults(BaseModel):
    appearance: AppearanceSummary
    voice: VoiceSummary
    fallback_voice: VoiceSummary | None = None


# ---- 角色配置 ----


class PersonaConfig(BaseModel):
    display_name: str = "小芸"
    user_nickname: str = "你"
    language: str = "zh-CN"
    reply_style: str = "gentle"
    system_prompt: str | None = None


class CharacterProfileOut(BaseModel):
    profile_id: str
    user_id: str
    appearance_asset_id: str
    appearance_version: int
    voice_asset_id: str
    voice_version: int
    persona_version: int
    persona: PersonaConfig
    pending_profile: dict | None = None


class SelectionRequest(BaseModel):
    appearance_asset_id: str
    voice_asset_id: str
    apply_mode: ApplyMode = ApplyMode.NEXT_SESSION


class SelectionResponse(BaseModel):
    profile: CharacterProfileOut
    applied: ApplyMode


class CombinationPreviewRequest(BaseModel):
    appearance_asset_id: str
    voice_asset_id: str
    text: str = Field(default="你好，很高兴见到你。", max_length=100)


class CombinationPreviewResponse(BaseModel):
    cache_key: str
    status: str  # pending | ready
    url: str | None = None


# ---- 会话 ----


class SessionCreateRequest(BaseModel):
    pass


class SessionOut(BaseModel):
    session_id: str
    user_id: str
    state: SessionState
    active_generation_id: str | None = None
    snapshot: dict
    created_at: datetime


class CancelResponse(BaseModel):
    session_id: str
    cancelled_generation_id: str | None = None


# ---- 声音业务 ----


class VoicePreviewRequest(BaseModel):
    voice_asset_id: str
    text: str = Field(min_length=1, max_length=200)


class VoicePreviewResponse(BaseModel):
    url: str
    duration_ms: int


class CloneChallengeResponse(BaseModel):
    challenge_id: str
    challenge_text: str
    consent_version: str
    consent_text: str


class VoiceCloneRequest(BaseModel):
    challenge_id: str
    consent_confirmed: bool
    ref_text: str
    name: str = Field(min_length=1, max_length=64)


class AssetStatusResponse(BaseModel):
    asset_id: str
    status: AssetStatus
    progress: int | None = None
    error_code: str | None = None
    sample_urls: list[str] = []


# ---- 健康 ----


class HealthResponse(BaseModel):
    api: str
    speech: str
    liveact: str
    default_appearance: str
    default_voice: str
    catalog: str
    gpu_busy: bool
    active_session: str | None
    precision: str
    status: str  # ready | degraded | not_ready


# ---- 情绪规划（§7.5）----


class EmotionPlan(BaseModel):
    reply: str
    emotion: Emotion = Emotion.NEUTRAL
    emotion_intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    voice_style: str = "neutral"
    expression: str = "neutral"
    micro_action: str = "none"
