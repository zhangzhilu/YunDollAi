"""声音路由：试听 / 设计 / 克隆 / 状态 / 确认 / 删除（§11.3、§6）。

试听不改变当前角色；克隆必须授权+挑战句；删除先切默认再远端清理。
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import get_settings
from packages.contracts.api import (
    AssetStatusResponse,
    CloneChallengeResponse,
    VoicePreviewRequest,
    VoicePreviewResponse,
)
from packages.contracts.enums import AssetStatus
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import models
from services.api.auth.deps import get_current_user
from services.api.fileserver import url_for_path
from services.voice import clone as clone_service
from services.voice.providers import TTSProvider, create_tts_provider

router = APIRouter(prefix="/voices", tags=["voices"])

_tts: TTSProvider | None = None


def _get_tts() -> TTSProvider:
    global _tts
    if _tts is None:
        settings = get_settings()
        _tts = create_tts_provider(
            settings.tts_provider,
            settings.tts_base_url,
            settings.tts_api_key,
            settings.tts_model,
            settings.media_root_path,
        )
    return _tts


@router.post("/preview", response_model=VoicePreviewResponse)
async def preview(
    body: VoicePreviewRequest,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> VoicePreviewResponse:
    """试听声音（不改变当前角色配置）。"""
    from sqlalchemy import select

    from services.api.catalog import service as catalog

    asset = await session.get(models.VoiceAsset, body.voice_asset_id)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "声音资产不存在", http_status=404)
    catalog.assert_visible(asset, user.id, user.role)
    catalog.assert_selectable(asset.status)

    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id,
        models.VoiceVersion.version == asset.current_version,
    )
    version = (await session.execute(stmt)).scalar_one()
    audio = await _get_tts().preview(version.provider_voice_id, body.text)
    return VoicePreviewResponse(url=url_for_path(str(audio.wav_path)) or "", duration_ms=audio.duration_ms)


@router.get("/clone/challenge", response_model=CloneChallengeResponse)
async def clone_challenge(user: models.User = Depends(get_current_user)) -> CloneChallengeResponse:
    challenge_id, text = clone_service.issue_challenge(user.id)
    return CloneChallengeResponse(
        challenge_id=challenge_id,
        challenge_text=text,
        consent_version=clone_service.CONSENT_VERSION,
        consent_text=clone_service.CONSENT_TEXT,
    )


@router.post("/clone", response_model=AssetStatusResponse, status_code=201)
async def clone(
    request: Request,
    file: UploadFile,
    challenge_id: str = Form(...),
    consent_confirmed: bool = Form(...),
    ref_text: str = Form(...),
    name: str = Form(...),
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    from pathlib import Path

    settings = get_settings()
    ip = request.client.host if request.client else ""
    asset = await clone_service.create_clone(
        session=session,
        user=user,
        tts=_get_tts(),
        audio_data=await file.read(),
        filename=file.filename or "audio.wav",
        challenge_id=challenge_id,
        ref_text=ref_text,
        consent_confirmed=consent_confirmed,
        name=name,
        voice_root=Path(settings.voice_root),
        ip_digest=hashlib.sha256(ip.encode()).hexdigest()[:16],
    )
    from sqlalchemy import select

    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id, models.VoiceVersion.version == asset.current_version
    )
    version = (await session.execute(stmt)).scalar_one()
    return AssetStatusResponse(
        asset_id=asset.id,
        status=asset.status,  # type: ignore[arg-type]
        sample_urls=[u for u in (url_for_path(p) for p in version.sample_paths) if u],
    )


@router.post("/design", response_model=AssetStatusResponse, status_code=201)
async def design(
    description: str = Form(...),
    name: str = Form(...),
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    """文字设计声音：Feature Flag + Provider 能力双重门禁（§6.1）。"""
    settings = get_settings()
    if not settings.voice_design_experimental:
        raise AppError(
            ErrorCode.PROVIDER_CAPABILITY_UNSUPPORTED,
            "声音设计为实验功能（VOICE_DESIGN_EXPERIMENTAL=false）",
            http_status=409,
        )
    tts = _get_tts()
    tts.require_capability("voice_design")
    candidates = await tts.design_voice(description)
    if not candidates:
        raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "声音设计服务未返回候选", http_status=503)

    from services.api import ids
    from services.api.models import VoiceAsset, VoiceVersion

    asset_id = ids.voice_id()
    asset = VoiceAsset(
        id=asset_id,
        name=name,
        source_type="USER_DESIGN",
        owner_id=user.id,
        visibility="PRIVATE",
        status=AssetStatus.PREVIEW_READY.value,
        current_version=1,
        provider=tts.name,
        license_ref=f"consent:{clone_service.CONSENT_VERSION}",
    )
    session.add(asset)
    candidate = candidates[0]
    audio = await tts.preview(candidate.voice_id, "你好，这是设计声音的试听。")
    from pathlib import Path

    sample_dir = Path(settings.voice_root) / asset_id / "v1"
    sample_dir.mkdir(parents=True, exist_ok=True)
    sample_path = sample_dir / "sample_00.wav"
    sample_path.write_bytes(audio.wav_path.read_bytes())
    session.add(
        VoiceVersion(
            id=f"{asset_id}_v1",
            asset_id=asset_id,
            version=1,
            provider_voice_id=candidate.voice_id,
            sample_paths=[str(sample_path)],
            capabilities=dict(tts.capabilities),
        )
    )
    return AssetStatusResponse(asset_id=asset_id, status=AssetStatus.PREVIEW_READY)


@router.get("/{voice_id}/status", response_model=AssetStatusResponse)
async def status(
    voice_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    asset = await session.get(models.VoiceAsset, voice_id)
    if asset is None or (asset.owner_id != user.id and user.role != "admin"):
        raise AppError(ErrorCode.NOT_FOUND, "声音资产不存在", http_status=404)
    from sqlalchemy import select

    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id, models.VoiceVersion.version == asset.current_version
    )
    version = (await session.execute(stmt)).scalar_one_or_none()
    return AssetStatusResponse(
        asset_id=asset.id,
        status=asset.status,  # type: ignore[arg-type]
        error_code=asset.error_code,
        sample_urls=[u for u in (url_for_path(p) for p in (version.sample_paths if version else [])) if u],
    )


@router.post("/{voice_id}/confirm-preview", response_model=AssetStatusResponse)
async def confirm_preview(
    voice_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    asset = await clone_service.confirm_preview(session, user, voice_id)
    return AssetStatusResponse(asset_id=asset.id, status=AssetStatus.READY)


@router.delete("/{voice_id}")
async def delete_voice(
    voice_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    asset = await clone_service.delete_voice(session, user, _get_tts(), voice_id)
    return {"deleted": voice_id, "status": asset.status}
