"""组合预览：按需生成 + 缓存键（§2.4）。

缓存键 = appearance_version + voice_version + preview_text_hash + liveact_model_version。
禁止预生成人物×声音笛卡尔积。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import get_settings
from packages.contracts.api import CombinationPreviewRequest, CombinationPreviewResponse
from services.api import models
from services.api.fileserver import url_for_path
from services.api.profiles.service import _validate_pair


def preview_cache_key(
    appearance_id: str,
    appearance_version: int,
    voice_id: str,
    voice_version: int,
    text: str,
    model_version: str,
) -> str:
    text_hash = hashlib.sha256(text.encode()).hexdigest()[:12]
    return f"{appearance_id}v{appearance_version}_{voice_id}v{voice_version}_{text_hash}_{model_version or 'nomodel'}"


async def request_combination_preview(
    session: AsyncSession, user: models.User, body: CombinationPreviewRequest
) -> CombinationPreviewResponse:
    """校验资产可见/READY 后查询缓存；未命中则创建 pending 任务记录。"""
    appearance, voice = await _validate_pair(session, user, body.appearance_asset_id, body.voice_asset_id)

    stmt = select(models.AppearanceVersion).where(
        models.AppearanceVersion.asset_id == appearance.id,
        models.AppearanceVersion.version == appearance.current_version,
    )
    app_version = (await session.execute(stmt)).scalar_one_or_none()
    model_version = app_version.liveact_model_version if app_version else ""

    key = preview_cache_key(
        appearance.id, appearance.current_version, voice.id, voice.current_version, body.text, model_version
    )

    stmt = select(models.MediaAsset).where(models.MediaAsset.cache_key == key)
    cached = (await session.execute(stmt)).scalar_one_or_none()
    if cached and Path(cached.path).is_file():
        return CombinationPreviewResponse(cache_key=key, status="ready", url=url_for_path(cached.path))

    # 创建 pending 任务：由 orchestrator 的预览队列异步生成（不阻塞请求）
    from services.api import ids

    settings = get_settings()
    job = models.GenerationJob(
        id=ids.job_id(),
        session_id="preview",
        turn_id="preview",
        job_type="preview",
        status="pending",
        metrics={
            "cache_key": key,
            "appearance_asset_id": appearance.id,
            "appearance_version": appearance.current_version,
            "voice_asset_id": voice.id,
            "voice_version": voice.current_version,
            "text": body.text,
            "owner_id": user.id,
            "out_path": str(settings.media_root_path / "previews" / f"{key}.mp4"),
        },
    )
    session.add(job)
    return CombinationPreviewResponse(cache_key=key, status="pending", url=None)
