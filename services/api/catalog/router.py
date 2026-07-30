"""目录路由：系统默认与人物/声音目录查询（§11.3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.api import (
    AppearanceDetail,
    AppearanceSummary,
    CatalogDefaults,
    VoiceDetail,
    VoiceSummary,
)
from packages.contracts.enums import AssetSourceType
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import models
from services.api.auth.deps import get_current_user
from services.api.catalog import service as catalog
from services.api.fileserver import url_for_path

router = APIRouter(prefix="/catalog", tags=["catalog"])


def _appearance_summary(
    asset: models.AppearanceAsset, version: models.AppearanceVersion | None
) -> AppearanceSummary:
    return AppearanceSummary(
        appearance_asset_id=asset.id,
        name=asset.name,
        source_type=AssetSourceType(asset.source_type),
        status=asset.status,  # type: ignore[arg-type]
        visibility=asset.visibility,  # type: ignore[arg-type]
        version=asset.current_version,
        is_default=asset.is_default,
        thumbnail_url=url_for_path(version.thumbnail_path if version else None),
        preview_url=url_for_path(version.preview_path if version else None),
    )


def _voice_summary(asset: models.VoiceAsset, version: models.VoiceVersion | None) -> VoiceSummary:
    samples = version.sample_paths if version else []
    return VoiceSummary(
        voice_asset_id=asset.id,
        name=asset.name,
        source_type=AssetSourceType(asset.source_type),
        status=asset.status,  # type: ignore[arg-type]
        visibility=asset.visibility,  # type: ignore[arg-type]
        version=asset.current_version,
        is_default=asset.is_default,
        provider=asset.provider,
        language=asset.language,
        tags=list(asset.tags or []),
        preview_url=url_for_path(samples[0] if samples else None),
    )


async def _current_appearance_version(
    session: AsyncSession, asset: models.AppearanceAsset
) -> models.AppearanceVersion | None:
    from sqlalchemy import select

    stmt = select(models.AppearanceVersion).where(
        models.AppearanceVersion.asset_id == asset.id,
        models.AppearanceVersion.version == asset.current_version,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _current_voice_version(
    session: AsyncSession, asset: models.VoiceAsset
) -> models.VoiceVersion | None:
    from sqlalchemy import select

    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id,
        models.VoiceVersion.version == asset.current_version,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


@router.get("/defaults", response_model=CatalogDefaults)
async def get_defaults(
    user: models.User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> CatalogDefaults:
    defaults = await catalog.get_system_defaults(session)
    appearance = await session.get(models.AppearanceAsset, defaults.default_appearance_id)
    voice = await session.get(models.VoiceAsset, defaults.default_voice_id)
    fallback = (
        await session.get(models.VoiceAsset, defaults.fallback_voice_id)
        if defaults.fallback_voice_id
        else None
    )
    if appearance is None or voice is None:
        raise AppError(ErrorCode.DEFAULT_ASSET_NOT_READY, "默认资产缺失", http_status=503)
    return CatalogDefaults(
        appearance=_appearance_summary(appearance, await _current_appearance_version(session, appearance)),
        voice=_voice_summary(voice, await _current_voice_version(session, voice)),
        fallback_voice=_voice_summary(fallback, await _current_voice_version(session, fallback))
        if fallback
        else None,
    )


@router.get("/appearances", response_model=list[AppearanceSummary])
async def list_appearances(
    scope: str = "all",
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[AppearanceSummary]:
    stmt = catalog.catalog_query(models.AppearanceAsset, scope, user.id)
    assets = (await session.execute(stmt)).scalars().all()
    return [_appearance_summary(a, await _current_appearance_version(session, a)) for a in assets]


@router.get("/voices", response_model=list[VoiceSummary])
async def list_voices(
    scope: str = "all",
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[VoiceSummary]:
    stmt = catalog.catalog_query(models.VoiceAsset, scope, user.id)
    assets = (await session.execute(stmt)).scalars().all()
    return [_voice_summary(a, await _current_voice_version(session, a)) for a in assets]


@router.get("/appearances/{appearance_id}", response_model=AppearanceDetail)
async def get_appearance(
    appearance_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AppearanceDetail:
    asset = await session.get(models.AppearanceAsset, appearance_id)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "人物资产不存在", http_status=404)
    catalog.assert_visible(asset, user.id, user.role)
    version = await _current_appearance_version(session, asset)
    state_media = {
        state: url_for_path(paths[0]) or ""
        for state, paths in (version.state_media.items() if version else [])
        if paths
    }
    summary = _appearance_summary(asset, version)
    return AppearanceDetail(
        **summary.model_dump(),
        state_media=state_media,
        error_code=asset.error_code,
        progress=asset.progress,
    )


@router.get("/voices/{voice_id}", response_model=VoiceDetail)
async def get_voice(
    voice_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> VoiceDetail:
    asset = await session.get(models.VoiceAsset, voice_id)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "声音资产不存在", http_status=404)
    catalog.assert_visible(asset, user.id, user.role)
    version = await _current_voice_version(session, asset)
    summary = _voice_summary(asset, version)
    return VoiceDetail(
        **summary.model_dump(),
        provider_voice_id=version.provider_voice_id if version else None,
        sample_urls=[u for u in (url_for_path(p) for p in (version.sample_paths if version else [])) if u],
        error_code=asset.error_code,
    )
