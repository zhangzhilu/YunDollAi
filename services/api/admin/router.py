"""管理路由：资产导入/发布/下架、系统默认设置、验收报告（§11.3 管理员）。

所有管理操作写审计日志（docs/business-rules.md §7）。
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AssetStatus
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import ids, models
from services.api.auth.deps import get_admin_user
from services.api.catalog import service as catalog

router = APIRouter(prefix="/admin", tags=["admin"])


async def _audit(
    session,
    actor: str,
    action: str,
    object_type: str,
    object_id: str,
    before: dict | None,
    after: dict | None,
    request: Request,
) -> None:
    ip = request.client.host if request.client else ""
    session.add(
        models.AuditLog(
            id=ids.audit_id(),
            actor_id=actor,
            action=action,
            object_type=object_type,
            object_id=object_id,
            before=before,
            after=after,
            ip_digest=hashlib.sha256(ip.encode()).hexdigest()[:16],
        )
    )


class SystemDefaultsRequest(BaseModel):
    default_appearance_id: str | None = None
    default_voice_id: str | None = None
    fallback_voice_id: str | None = None


async def _publish(session, model, asset_id: str, request: Request, actor: str, kind: str) -> dict:
    asset = await session.get(model, asset_id, with_for_update=True)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "资产不存在", http_status=404)
    catalog.ensure_transition(AssetStatus(asset.status), AssetStatus.READY)
    before = {"status": asset.status, "visibility": asset.visibility}
    asset.status = AssetStatus.READY.value
    asset.visibility = "PUBLIC"
    session.add(asset)
    await _audit(session, actor, "publish", kind, asset_id, before, {"status": "READY"}, request)
    return {"published": asset_id}


async def _unpublish(session, model, asset_id: str, request: Request, actor: str, kind: str) -> dict:
    asset = await session.get(model, asset_id, with_for_update=True)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "资产不存在", http_status=404)
    before = {"status": asset.status}
    await catalog.unpublish_asset(session, asset)
    await _audit(session, actor, "unpublish", kind, asset_id, before, {"status": "UNPUBLISHED"}, request)
    return {"unpublished": asset_id}


@router.post("/appearances/{asset_id}/publish")
async def publish_appearance(
    asset_id: str,
    request: Request,
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _publish(session, models.AppearanceAsset, asset_id, request, admin.id, "appearance")


@router.post("/appearances/{asset_id}/unpublish")
async def unpublish_appearance(
    asset_id: str,
    request: Request,
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _unpublish(session, models.AppearanceAsset, asset_id, request, admin.id, "appearance")


@router.post("/voices/{asset_id}/publish")
async def publish_voice(
    asset_id: str,
    request: Request,
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _publish(session, models.VoiceAsset, asset_id, request, admin.id, "voice")


@router.post("/voices/{asset_id}/unpublish")
async def unpublish_voice(
    asset_id: str,
    request: Request,
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _unpublish(session, models.VoiceAsset, asset_id, request, admin.id, "voice")


@router.put("/system-defaults")
async def put_system_defaults(
    body: SystemDefaultsRequest,
    request: Request,
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """更换系统默认：每个字段在事务内原子切换（禁止没有/两个默认）。"""
    defaults = await catalog.get_system_defaults(session)
    before = {
        "default_appearance_id": defaults.default_appearance_id,
        "default_voice_id": defaults.default_voice_id,
        "fallback_voice_id": defaults.fallback_voice_id,
    }
    if body.default_appearance_id:
        await catalog.set_default_appearance(session, body.default_appearance_id)
    if body.default_voice_id:
        await catalog.set_default_voice(session, body.default_voice_id)
    if body.fallback_voice_id is not None:
        fallback = await session.get(models.VoiceAsset, body.fallback_voice_id)
        if fallback is None:
            raise AppError(ErrorCode.NOT_FOUND, "备用声音不存在", http_status=404)
        catalog.assert_selectable(fallback.status)
        defaults.fallback_voice_id = body.fallback_voice_id
        session.add(defaults)
    await _audit(
        session, admin.id, "default.change", "system_defaults", "1", before, body.model_dump(), request
    )
    return {"system_defaults": body.model_dump()}


@router.get("/assets/validation-report")
async def validation_report(
    admin: models.User = Depends(get_admin_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """资产验收报告：默认资产健康 + 预置 READY 比例 + 失败原因分布。"""
    from sqlalchemy import func, select

    from services.api.health import checks

    appearance = await checks.check_default_appearance(session)
    voice = await checks.check_default_voice(session)

    def _rows(model):
        return select(model.status, func.count()).group_by(model.status)

    app_rows = (await session.execute(_rows(models.AppearanceAsset))).all()
    voice_rows = (await session.execute(_rows(models.VoiceAsset))).all()
    return {
        "default_appearance": appearance,
        "default_voice": voice,
        "appearance_status_distribution": {r[0]: r[1] for r in app_rows},
        "voice_status_distribution": {r[0]: r[1] for r in voice_rows},
    }
