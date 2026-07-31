"""角色配置领域逻辑：首次绑定默认、原子选择、pending_profile（§2.3、§2.8）。

PUT /selection 必须在一个事务中同时校验人物和声音；任一失败整体回滚。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.api import CharacterProfileOut, PersonaConfig
from packages.contracts.enums import ApplyMode, AssetStatus
from packages.contracts.errors import AppError, ErrorCode
from services.api import ids, models
from services.api.catalog import service as catalog


def profile_to_out(profile: models.CharacterProfile) -> CharacterProfileOut:
    return CharacterProfileOut(
        profile_id=profile.id,
        user_id=profile.user_id,
        appearance_asset_id=profile.appearance_asset_id,
        appearance_version=profile.appearance_version,
        voice_asset_id=profile.voice_asset_id,
        voice_version=profile.voice_version,
        persona_version=profile.persona_version,
        persona=PersonaConfig(**(profile.persona_config or {})),
        pending_profile=profile.pending_profile,
    )


async def get_or_create_profile(session: AsyncSession, user: models.User) -> models.CharacterProfile:
    """首次登录自动绑定系统默认人物 + 默认声音（§2.3）。"""
    from sqlalchemy import select

    stmt = select(models.CharacterProfile).where(models.CharacterProfile.user_id == user.id)
    profile = (await session.execute(stmt)).scalar_one_or_none()
    if profile is not None:
        return profile

    defaults = await catalog.get_system_defaults(session)
    appearance = await session.get(models.AppearanceAsset, defaults.default_appearance_id)
    voice = await session.get(models.VoiceAsset, defaults.default_voice_id)
    if appearance is None or appearance.status != AssetStatus.READY.value:
        raise AppError(ErrorCode.DEFAULT_ASSET_NOT_READY, "默认人物未就绪", http_status=503)
    if voice is None or voice.status != AssetStatus.READY.value:
        raise AppError(ErrorCode.DEFAULT_ASSET_NOT_READY, "默认声音未就绪", http_status=503)

    profile = models.CharacterProfile(
        id=ids.profile_id(),
        user_id=user.id,
        appearance_asset_id=appearance.id,
        appearance_version=appearance.current_version,
        voice_asset_id=voice.id,
        voice_version=voice.current_version,
        persona_config=dict(defaults.default_profile_config or {}),
    )
    session.add(profile)
    await session.flush()
    return profile


async def _validate_pair(
    session: AsyncSession, user: models.User, appearance_asset_id: str, voice_asset_id: str
) -> tuple[models.AppearanceAsset, models.VoiceAsset]:
    """同事务内校验人物与声音：READY + 可见；任一失败抛错 → 整体回滚。"""
    appearance = await session.get(models.AppearanceAsset, appearance_asset_id, with_for_update=True)
    voice = await session.get(models.VoiceAsset, voice_asset_id, with_for_update=True)
    if appearance is None:
        raise AppError(ErrorCode.NOT_FOUND, f"人物资产不存在: {appearance_asset_id}", http_status=404)
    if voice is None:
        raise AppError(ErrorCode.NOT_FOUND, f"声音资产不存在: {voice_asset_id}", http_status=404)
    catalog.assert_visible(appearance, user.id, user.role)
    catalog.assert_visible(voice, user.id, user.role)
    catalog.assert_selectable(appearance.status)
    catalog.assert_selectable(voice.status)
    return appearance, voice


async def active_session_id(session: AsyncSession, user_id: str) -> str | None:
    from sqlalchemy import select

    stmt = select(models.Session.id).where(models.Session.user_id == user_id, models.Session.ended.is_(False))
    return (await session.execute(stmt)).scalar_one_or_none()


async def has_active_session(session: AsyncSession, user_id: str) -> bool:
    return await active_session_id(session, user_id) is not None


async def update_selection(
    session: AsyncSession,
    user: models.User,
    appearance_asset_id: str,
    voice_asset_id: str,
    apply_mode: ApplyMode,
) -> tuple[models.CharacterProfile, ApplyMode]:
    """原子选择：无活跃会话直接更新；有活跃会话写 pending_profile（§2.8）。"""
    appearance, voice = await _validate_pair(session, user, appearance_asset_id, voice_asset_id)
    profile = await get_or_create_profile(session, user)

    active = await has_active_session(session, user.id)
    if active or (apply_mode is ApplyMode.NEXT_SESSION and active):
        # 有活跃会话：只允许写入 pending，下一会话应用
        profile.pending_profile = {
            "appearance_asset_id": appearance.id,
            "appearance_version": appearance.current_version,
            "voice_asset_id": voice.id,
            "voice_version": voice.current_version,
        }
        session.add(profile)
        return profile, ApplyMode.NEXT_SESSION

    profile.appearance_asset_id = appearance.id
    profile.appearance_version = appearance.current_version
    profile.voice_asset_id = voice.id
    profile.voice_version = voice.current_version
    profile.pending_profile = None
    session.add(profile)
    return profile, ApplyMode.NOW


async def apply_pending(session: AsyncSession, user: models.User) -> models.CharacterProfile:
    """无活跃会话时把 pending_profile 应用为当前配置。"""
    profile = await get_or_create_profile(session, user)
    if not profile.pending_profile:
        return profile
    if await has_active_session(session, user.id):
        raise AppError(
            ErrorCode.SESSION_STATE_INVALID, "存在活跃会话，pending 配置将在下一会话自动应用", http_status=409
        )

    pending = profile.pending_profile
    appearance, voice = await _validate_pair(
        session, user, pending["appearance_asset_id"], pending["voice_asset_id"]
    )
    profile.appearance_asset_id = appearance.id
    profile.appearance_version = appearance.current_version
    profile.voice_asset_id = voice.id
    profile.voice_version = voice.current_version
    profile.pending_profile = None
    session.add(profile)
    return profile


async def switch_references_to_default(
    session: AsyncSession, kind: str, asset_id: str, owner_id: str
) -> None:
    """删除自定义资产前：把引用原子切换到系统默认（§5.7、§6.7）。"""
    from sqlalchemy import select

    defaults = await catalog.get_system_defaults(session)
    # 所有引用该资产的 profile 全部切换（防御性处理，正常只有所有者引用）
    if kind == "appearance":
        stmt_all = (
            select(models.CharacterProfile)
            .where(models.CharacterProfile.appearance_asset_id == asset_id)
            .with_for_update()
        )
        target_default = defaults.default_appearance_id
        key = "appearance"
    else:
        stmt_all = (
            select(models.CharacterProfile)
            .where(models.CharacterProfile.voice_asset_id == asset_id)
            .with_for_update()
        )
        target_default = defaults.default_voice_id
        key = "voice"
    affected = (await session.execute(stmt_all)).scalars().all()
    for profile in affected:
        if key == "appearance":
            profile.appearance_asset_id = target_default
            default_asset = await session.get(models.AppearanceAsset, target_default)
            profile.appearance_version = default_asset.current_version
        else:
            profile.voice_asset_id = target_default
            default_asset = await session.get(models.VoiceAsset, target_default)
            profile.voice_version = default_asset.current_version
        # pending 中若引用被删资产，一并清除
        if profile.pending_profile and profile.pending_profile.get(f"{key}_asset_id") == asset_id:
            profile.pending_profile = None
        session.add(profile)
