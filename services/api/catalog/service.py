"""资产目录领域逻辑：状态机、可见性、默认唯一性（docs/business-rules.md §1-§2）。

所有写路径必须通过本模块的守卫函数，禁止路由层直接改状态。
"""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AssetSourceType, AssetStatus, UserRole, Visibility
from packages.contracts.errors import AppError, ErrorCode
from services.api import models

#: 允许的状态迁移（人物与声音共用；声音无 NORMALIZING/PROVISIONING 语义但复用集合无碍）
ALLOWED_TRANSITIONS: dict[AssetStatus, frozenset[AssetStatus]] = {
    AssetStatus.DRAFT: frozenset({AssetStatus.VALIDATING, AssetStatus.DELETED}),
    AssetStatus.VALIDATING: frozenset(
        {AssetStatus.NORMALIZING, AssetStatus.PROCESSING, AssetStatus.PROVISIONING, AssetStatus.FAILED}
    ),
    AssetStatus.NORMALIZING: frozenset({AssetStatus.PROVISIONING, AssetStatus.FAILED}),
    AssetStatus.PROVISIONING: frozenset({AssetStatus.PREVIEW_READY, AssetStatus.FAILED}),
    AssetStatus.PROCESSING: frozenset({AssetStatus.PREVIEW_READY, AssetStatus.FAILED}),
    AssetStatus.PREVIEW_READY: frozenset(
        {AssetStatus.READY, AssetStatus.FAILED, AssetStatus.PROVISIONING, AssetStatus.PROCESSING}
    ),
    AssetStatus.READY: frozenset(
        {AssetStatus.UNPUBLISHED, AssetStatus.DELETE_PENDING, AssetStatus.VALIDATING}
    ),
    AssetStatus.FAILED: frozenset({AssetStatus.VALIDATING, AssetStatus.DELETE_PENDING, AssetStatus.DELETED}),
    AssetStatus.UNPUBLISHED: frozenset({AssetStatus.READY, AssetStatus.DELETE_PENDING}),
    AssetStatus.DELETE_PENDING: frozenset({AssetStatus.DELETED}),
    AssetStatus.DELETED: frozenset(),
}


def ensure_transition(current: AssetStatus, target: AssetStatus) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise AppError(
            ErrorCode.CONFLICT,
            f"非法状态迁移: {current.value} → {target.value}",
            http_status=409,
        )


def is_system_type(source_type: str) -> bool:
    return source_type in {AssetSourceType.SYSTEM_DEFAULT.value, AssetSourceType.SYSTEM_PRESET.value}


def assert_selectable(status: str) -> None:
    """只有 READY 资产可被选择/激活（§1.5 规则 2）。"""
    if status != AssetStatus.READY.value:
        raise AppError(
            ErrorCode.ASSET_NOT_READY,
            f"资产当前状态为 {status}，只有 READY 资产可被选择",
            http_status=409,
        )


def assert_visible(asset: models.AppearanceAsset | models.VoiceAsset, user_id: str, role: str) -> None:
    """可见性：系统资产 READY+PUBLISHED 对所有用户可见；私有资产仅所有者与管理员。"""
    if role == UserRole.ADMIN.value:
        return
    if asset.visibility == Visibility.PUBLIC.value and asset.status == AssetStatus.READY.value:
        return
    if asset.visibility == Visibility.PRIVATE.value and asset.owner_id == user_id:
        return
    raise AppError(ErrorCode.ASSET_NOT_VISIBLE, "无权访问该资产", http_status=403)


def catalog_query(model: type, scope: str, user_id: str) -> Select:
    """目录查询：system=系统已发布资产；mine=我的私有资产（排除 DELETED）；all=两者并集。"""
    stmt = select(model).where(model.status != AssetStatus.DELETED.value)
    if scope == "system":
        stmt = stmt.where(
            model.visibility == Visibility.PUBLIC.value,
            model.status == AssetStatus.READY.value,
        )
    elif scope == "mine":
        stmt = stmt.where(model.owner_id == user_id)
    else:  # all
        stmt = stmt.where(
            (model.visibility == Visibility.PUBLIC.value) & (model.status == AssetStatus.READY.value)
            | (model.owner_id == user_id)
        )
    return stmt.order_by(model.created_at.asc())


async def get_system_defaults(session: AsyncSession) -> models.SystemDefaults:
    defaults = await session.get(models.SystemDefaults, 1)
    if defaults is None:
        raise AppError(
            ErrorCode.DEFAULT_ASSET_NOT_READY, "系统默认资产未初始化（请先运行 seed）", http_status=503
        )
    return defaults


async def set_default_appearance(session: AsyncSession, new_default_id: str) -> None:
    """更换默认人物：单事务内校验 READY → 清旧标记 → 设新标记（规则：禁止没有/两个默认）。"""
    asset = await session.get(models.AppearanceAsset, new_default_id, with_for_update=True)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, f"人物资产不存在: {new_default_id}", http_status=404)
    assert_selectable(asset.status)

    defaults = await get_system_defaults(session)
    old = await session.get(models.AppearanceAsset, defaults.default_appearance_id, with_for_update=True)
    if old is not None:
        old.is_default = False
        if old.source_type == AssetSourceType.SYSTEM_DEFAULT.value:
            old.source_type = AssetSourceType.SYSTEM_PRESET.value  # 旧默认降级为预置，不删除
    asset.is_default = True
    asset.source_type = AssetSourceType.SYSTEM_DEFAULT.value
    asset.visibility = Visibility.PUBLIC.value
    defaults.default_appearance_id = new_default_id
    session.add_all([asset, defaults] + ([old] if old else []))


async def set_default_voice(session: AsyncSession, new_default_id: str) -> None:
    """更换默认声音（同事务规则同人物）。"""
    asset = await session.get(models.VoiceAsset, new_default_id, with_for_update=True)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, f"声音资产不存在: {new_default_id}", http_status=404)
    assert_selectable(asset.status)

    defaults = await get_system_defaults(session)
    old = await session.get(models.VoiceAsset, defaults.default_voice_id, with_for_update=True)
    if old is not None:
        old.is_default = False
        if old.source_type == AssetSourceType.SYSTEM_DEFAULT.value:
            old.source_type = AssetSourceType.SYSTEM_PRESET.value
    asset.is_default = True
    asset.source_type = AssetSourceType.SYSTEM_DEFAULT.value
    asset.visibility = Visibility.PUBLIC.value
    defaults.default_voice_id = new_default_id
    session.add_all([asset, defaults] + ([old] if old else []))


async def unpublish_asset(session: AsyncSession, asset: models.AppearanceAsset | models.VoiceAsset) -> None:
    """下架预置资产：新会话不可选；系统默认必须先换默认（§5.3）。"""
    if asset.is_default:
        raise AppError(
            ErrorCode.SYSTEM_ASSET_IMMUTABLE,
            "系统默认资产不能直接下架，请先在事务中指定新默认",
            http_status=409,
        )
    ensure_transition(AssetStatus(asset.status), AssetStatus.UNPUBLISHED)
    asset.status = AssetStatus.UNPUBLISHED.value
    session.add(asset)
