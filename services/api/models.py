"""SQLAlchemy 数据模型（《数字人女友项目V1.0》§11.1，共 14 张表）。

资产领域规则：
- appearance/voice 资产表只存当前指针，大文件与版本细节在 *_versions；
- system_defaults 全表恒为一行，默认人物/默认声音全局唯一；
- 会话快照不可变，当前会话只读快照。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from packages.contracts.enums import AssetStatus, SessionState, UserRole, Visibility
from packages.database.engine import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default=UserRole.USER.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    profile: Mapped[CharacterProfile | None] = relationship(back_populates="user", uselist=False)


class AppearanceAsset(Base):
    __tablename__ = "appearance_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    source_type: Mapped[str] = mapped_column(String(32), index=True)
    owner_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("users.id"), nullable=True, index=True
    )
    visibility: Mapped[str] = mapped_column(String(16), default=Visibility.PRIVATE.value)
    status: Mapped[str] = mapped_column(String(24), default=AssetStatus.DRAFT.value, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    license_ref: Mapped[str] = mapped_column(String(256), default="")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    versions: Mapped[list[AppearanceVersion]] = relationship(
        back_populates="asset", cascade="all, delete-orphan"
    )


class AppearanceVersion(Base):
    __tablename__ = "appearance_versions"
    __table_args__ = (UniqueConstraint("asset_id", "version", name="uq_appearance_version"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset_id: Mapped[str] = mapped_column(String(64), ForeignKey("appearance_assets.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    root_path: Mapped[str] = mapped_column(String(512))  # data/appearances/{id}/{version}
    source_image_path: Mapped[str] = mapped_column(String(512), default="")
    normalized_416x720: Mapped[str] = mapped_column(String(512), default="")
    normalized_512x512: Mapped[str] = mapped_column(String(512), default="")
    thumbnail_path: Mapped[str] = mapped_column(String(512), default="")
    state_media: Mapped[dict] = mapped_column(
        JSON, default=dict
    )  # {"idle": [paths], "listening": [...], ...}
    preview_path: Mapped[str] = mapped_column(String(512), default="")
    detection_report: Mapped[dict] = mapped_column(JSON, default=dict)
    file_hashes: Mapped[dict] = mapped_column(JSON, default=dict)
    liveact_model_version: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    asset: Mapped[AppearanceAsset] = relationship(back_populates="versions")


class VoiceAsset(Base):
    __tablename__ = "voice_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    source_type: Mapped[str] = mapped_column(String(32), index=True)
    owner_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("users.id"), nullable=True, index=True
    )
    visibility: Mapped[str] = mapped_column(String(16), default=Visibility.PRIVATE.value)
    status: Mapped[str] = mapped_column(String(24), default=AssetStatus.DRAFT.value, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    provider: Mapped[str] = mapped_column(String(64), default="")
    language: Mapped[str] = mapped_column(String(16), default="zh-CN")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    license_ref: Mapped[str] = mapped_column(String(256), default="")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    versions: Mapped[list[VoiceVersion]] = relationship(back_populates="asset", cascade="all, delete-orphan")


class VoiceVersion(Base):
    __tablename__ = "voice_versions"
    __table_args__ = (UniqueConstraint("asset_id", "version", name="uq_voice_version"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset_id: Mapped[str] = mapped_column(String(64), ForeignKey("voice_assets.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    provider_voice_id: Mapped[str] = mapped_column(String(128), default="")
    ref_audio_path: Mapped[str] = mapped_column(String(512), default="")
    ref_text: Mapped[str] = mapped_column(Text, default="")
    sample_paths: Mapped[list] = mapped_column(JSON, default=list)
    capabilities: Mapped[dict] = mapped_column(JSON, default=dict)
    quality_report: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    asset: Mapped[VoiceAsset] = relationship(back_populates="versions")


class VoiceConsent(Base):
    """声音克隆授权与审计（§6.6）。"""

    __tablename__ = "voice_consents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id"), index=True)
    voice_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consent_version: Mapped[str] = mapped_column(String(32))
    challenge_id: Mapped[str] = mapped_column(String(64))
    challenge_text: Mapped[str] = mapped_column(Text)
    challenge_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    ip_digest: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CharacterProfile(Base):
    __tablename__ = "character_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id"), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128), default="我的角色")
    appearance_asset_id: Mapped[str] = mapped_column(String(64), ForeignKey("appearance_assets.id"))
    appearance_version: Mapped[int] = mapped_column(Integer)
    voice_asset_id: Mapped[str] = mapped_column(String(64), ForeignKey("voice_assets.id"))
    voice_version: Mapped[int] = mapped_column(Integer)
    persona_version: Mapped[int] = mapped_column(Integer, default=1)
    persona_config: Mapped[dict] = mapped_column(JSON, default=dict)
    pending_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="profile")


class SystemDefaults(Base):
    """全表恒为一行（id=1）；默认资产全局唯一由本表事务保证。"""

    __tablename__ = "system_defaults"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_appearance_id: Mapped[str] = mapped_column(String(64), ForeignKey("appearance_assets.id"))
    default_voice_id: Mapped[str] = mapped_column(String(64), ForeignKey("voice_assets.id"))
    fallback_voice_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("voice_assets.id"), nullable=True
    )
    default_profile_config: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id"), index=True)
    profile_id: Mapped[str] = mapped_column(String(64), ForeignKey("character_profiles.id"))
    state: Mapped[str] = mapped_column(String(24), default=SessionState.IDLE.value)
    active_generation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    turn_counter: Mapped[int] = mapped_column(Integer, default=0)
    ended: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    snapshot: Mapped[SessionAssetSnapshot | None] = relationship(back_populates="session", uselist=False)


class SessionAssetSnapshot(Base):
    """会话启动时锁定的不可变资产快照（§11.2）。"""

    __tablename__ = "session_asset_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey("sessions.id"), unique=True)
    profile_id: Mapped[str] = mapped_column(String(64))
    appearance_asset_id: Mapped[str] = mapped_column(String(64))
    appearance_version: Mapped[int] = mapped_column(Integer)
    reference_image_path: Mapped[str] = mapped_column(String(512))
    voice_asset_id: Mapped[str] = mapped_column(String(64))
    voice_version: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(64))
    provider_voice_id: Mapped[str] = mapped_column(String(128))
    persona_version: Mapped[int] = mapped_column(Integer)
    persona_config: Mapped[dict] = mapped_column(JSON, default=dict)
    liveact_model_version: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[Session] = relationship(back_populates="snapshot")


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey("sessions.id"), index=True)
    turn_seq: Mapped[int] = mapped_column(Integer)
    user_text: Mapped[str] = mapped_column(Text, default="")
    assistant_text: Mapped[str] = mapped_column(Text, default="")
    emotion: Mapped[str] = mapped_column(String(32), default="neutral")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GenerationJob(Base):
    """TTS/LiveAct/Mux/校验的耗时与错误（§11.1、§15.2）。"""

    __tablename__ = "generation_jobs"
    __table_args__ = (Index("ix_jobs_session_turn", "session_id", "turn_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # generation_id
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey("sessions.id"), index=True)
    turn_id: Mapped[str] = mapped_column(String(64))
    segment_index: Mapped[int] = mapped_column(Integer, default=0)
    job_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    media_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MediaAsset(Base):
    __tablename__ = "media_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    path: Mapped[str] = mapped_column(String(512), unique=True)
    purpose: Mapped[str] = mapped_column(String(32))  # response | preview | sample | state
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    cache_key: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(64), index=True)  # user_id 或 "system"
    action: Mapped[str] = mapped_column(
        String(64), index=True
    )  # default.change / publish / unpublish / clone / delete / login ...
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[str] = mapped_column(String(64))
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip_digest: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
