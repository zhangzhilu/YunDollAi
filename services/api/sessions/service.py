"""会话领域逻辑：创建（生成不可变快照）、查询、取消、结束（§2.8、§10.4）。

取消模型：任何异步结果发送前必须校验 generation_id 与 session.active_generation_id 一致。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AssetStatus, SessionState
from packages.contracts.errors import AppError, ErrorCode
from services.api import ids, models
from services.api.profiles import service as profiles


async def create_session(session: AsyncSession, user: models.User) -> models.Session:
    """创建会话并锁定资产快照；资产未 READY 则回退默认（若配置允许）。"""
    profile = await profiles.get_or_create_profile(session, user)

    # 若存在 pending_profile 且无活跃会话，先应用
    if profile.pending_profile and not await profiles.has_active_session(session, user.id):
        profile = await profiles.apply_pending(session, user)

    appearance = await session.get(models.AppearanceAsset, profile.appearance_asset_id)
    voice = await session.get(models.VoiceAsset, profile.voice_asset_id)

    # 资产回退：人物/声音非 READY 时按规则回退默认（docs/business-rules.md §5）
    from services.api.catalog import service as catalog

    defaults = await catalog.get_system_defaults(session)
    if appearance is None or appearance.status != AssetStatus.READY.value:
        appearance = await session.get(models.AppearanceAsset, defaults.default_appearance_id)
        if appearance is None or appearance.status != AssetStatus.READY.value:
            raise AppError(ErrorCode.DEFAULT_ASSET_NOT_READY, "默认人物未就绪，无法创建会话", http_status=503)
    if voice is None or voice.status != AssetStatus.READY.value:
        voice = await session.get(models.VoiceAsset, defaults.default_voice_id)
        if voice is None or voice.status != AssetStatus.READY.value:
            raise AppError(ErrorCode.DEFAULT_ASSET_NOT_READY, "默认声音未就绪，无法创建会话", http_status=503)

    stmt = select(models.AppearanceVersion).where(
        models.AppearanceVersion.asset_id == appearance.id,
        models.AppearanceVersion.version == appearance.current_version,
    )
    appearance_version = (await session.execute(stmt)).scalar_one_or_none()
    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == voice.id,
        models.VoiceVersion.version == voice.current_version,
    )
    voice_version = (await session.execute(stmt)).scalar_one_or_none()

    # 2026-08-01 拓扑反转：FlashHead Lite 期望 512×512 输入；旧的 416×720 是 LiveAct 双卡规格，
    # 当参考图喂给 FlashHead 会出现"参考图找不到/默认占位"问题。
    reference_image = appearance_version.normalized_512x512 if appearance_version else ""
    provider_voice_id = voice_version.provider_voice_id if voice_version else ""

    sess = models.Session(
        id=ids.session_id(),
        user_id=user.id,
        profile_id=profile.id,
        state=SessionState.IDLE.value,
    )
    session.add(sess)
    await session.flush()

    snapshot = models.SessionAssetSnapshot(
        id=ids.new_id("snapshot"),
        session_id=sess.id,
        profile_id=profile.id,
        appearance_asset_id=appearance.id,
        appearance_version=appearance.current_version,
        reference_image_path=reference_image,
        voice_asset_id=voice.id,
        voice_version=voice.current_version,
        provider=voice.provider,
        provider_voice_id=provider_voice_id,
        persona_version=profile.persona_version,
        persona_config=dict(profile.persona_config or {}),
        liveact_model_version=appearance_version.liveact_model_version if appearance_version else "",
    )
    session.add(snapshot)
    await session.flush()
    sess.snapshot = snapshot
    return sess


def assert_generation_active(sess: models.Session, generation_id: str) -> None:
    """generation_id 强校验：旧回答永不回流（§10.4）。"""
    if sess.active_generation_id != generation_id:
        raise AppError(ErrorCode.GENERATION_CANCELLED, "generation_id 已失效", http_status=409)


async def cancel_active(session: AsyncSession, sess: models.Session) -> str | None:
    """取消当前 generation：置空 active_generation_id（旧结果自然失效）。"""
    cancelled = sess.active_generation_id
    sess.active_generation_id = None
    sess.state = SessionState.LISTENING.value
    if cancelled:
        stmt = select(models.GenerationJob).where(models.GenerationJob.id == cancelled).with_for_update()
        job = (await session.execute(stmt)).scalar_one_or_none()
        if job and job.status in {"pending", "running"}:
            job.status = "cancelled"
            session.add(job)
    session.add(sess)
    return cancelled


async def end_session(session: AsyncSession, sess: models.Session) -> None:
    await cancel_active(session, sess)
    sess.ended = True
    sess.state = SessionState.OFFLINE.value
    session.add(sess)


async def sweep_stale_sessions(session: AsyncSession) -> int:
    """启动清扫：API 重启会断开全部 WS 与媒体管线，任何 ended=False 的会话
    都不可能存活，统一收尾为 OFFLINE。否则会话创建被"单活跃会话"限制
    永久挡住（409），表现为前端"会话创建失败"+空白背景。返回清扫数量。"""
    stmt = select(models.Session).where(models.Session.ended.is_(False))
    stale = (await session.execute(stmt)).scalars().all()
    for sess in stale:
        sess.ended = True
        sess.state = SessionState.OFFLINE.value
        session.add(sess)
    return len(stale)
