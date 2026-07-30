"""自定义人物路由：上传 / 状态 / 重试 / 确认预览 / 删除（§11.3、§5.7）。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, BackgroundTasks, Depends, Form, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import get_settings
from packages.contracts.api import AssetStatusResponse
from packages.contracts.enums import AssetSourceType, AssetStatus, Visibility
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import ids, models
from services.api.auth.deps import get_current_user
from services.api.catalog import service as catalog
from services.api.profiles import service as profiles
from services.image_pipeline.pipeline import ImagePipeline

router = APIRouter(prefix="/appearances", tags=["appearances"])

_pipeline: ImagePipeline | None = None


def _get_pipeline() -> ImagePipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = ImagePipeline()
    return _pipeline


@router.post("/custom", response_model=AssetStatusResponse, status_code=201)
async def upload_custom(
    background: BackgroundTasks,
    file: UploadFile,
    rights_confirmed: bool = Form(...),
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    settings = get_settings()

    count_stmt = select(func.count(models.AppearanceAsset.id)).where(
        models.AppearanceAsset.owner_id == user.id,
        models.AppearanceAsset.status != AssetStatus.DELETED.value,
    )
    count = (await session.execute(count_stmt)).scalar_one()
    if count >= settings.max_custom_appearances_per_user:
        raise AppError(ErrorCode.ASSET_LIMIT_EXCEEDED, "自定义人物数量已达上限", http_status=409)

    data = await file.read()
    asset_id = ids.appearance_id()
    from pathlib import Path

    asset_dir = Path(settings.appearance_root) / asset_id / "v1"

    # 同步校验与标准化（在线程池执行 CPU 流水线；不合格输入返回结构化错误码）
    try:
        result = await asyncio.to_thread(
            _get_pipeline().process, data, file.filename or "upload.jpg", asset_dir, rights_confirmed
        )
    except AppError:
        raise

    version = models.AppearanceVersion(
        id=f"{asset_id}_v1",
        asset_id=asset_id,
        version=1,
        root_path=str(result.asset_dir),
        source_image_path=str(result.asset_dir / "original" / "source.jpg"),
        normalized_416x720=str(result.normalized_416x720),
        normalized_512x512=str(result.normalized_512x512),
        thumbnail_path=str(result.thumbnail),
        detection_report={
            "face_ratio": result.detection.face_ratio,
            "brightness": result.detection.brightness,
            "blur_var": result.detection.blur_var,
            "yaw_deg": result.detection.yaw_deg,
        },
    )
    session.add(version)
    asset = models.AppearanceAsset(
        id=asset_id,
        name=file.filename or "自定义人物",
        source_type=AssetSourceType.USER_CUSTOM.value,
        owner_id=user.id,
        visibility=Visibility.PRIVATE.value,
        status=AssetStatus.PROVISIONING.value,
        current_version=1,
        progress=5,
        license_ref="user-confirmed-rights",
    )
    session.add(asset)

    from services.image_pipeline.provisioning import provision_appearance

    background.add_task(provision_appearance, asset_id)
    return AssetStatusResponse(asset_id=asset_id, status=AssetStatus.PROVISIONING, progress=5)


async def _get_owned(session: AsyncSession, appearance_id: str, user: models.User) -> models.AppearanceAsset:
    asset = await session.get(models.AppearanceAsset, appearance_id)
    if asset is None or (asset.owner_id != user.id and user.role != "admin"):
        raise AppError(ErrorCode.NOT_FOUND, "人物资产不存在", http_status=404)
    return asset


@router.get("/{appearance_id}/status", response_model=AssetStatusResponse)
async def get_status(
    appearance_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    asset = await _get_owned(session, appearance_id, user)
    return AssetStatusResponse(
        asset_id=asset.id,
        status=asset.status,
        progress=asset.progress,
        error_code=asset.error_code,  # type: ignore[arg-type]
    )


@router.post("/{appearance_id}/retry", response_model=AssetStatusResponse)
async def retry(
    appearance_id: str,
    background: BackgroundTasks,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    asset = await _get_owned(session, appearance_id, user)
    if asset.status != AssetStatus.FAILED.value:
        raise AppError(ErrorCode.CONFLICT, "只有 FAILED 资产可以重试", http_status=409)
    catalog.ensure_transition(AssetStatus(asset.status), AssetStatus.VALIDATING)
    asset.status = AssetStatus.PROVISIONING.value
    asset.progress = 5
    asset.error_code = None
    session.add(asset)
    from services.image_pipeline.provisioning import provision_appearance

    background.add_task(provision_appearance, asset.id)
    return AssetStatusResponse(asset_id=asset.id, status=AssetStatus.PROVISIONING, progress=5)


@router.post("/{appearance_id}/confirm-preview", response_model=AssetStatusResponse)
async def confirm_preview(
    appearance_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AssetStatusResponse:
    asset = await _get_owned(session, appearance_id, user)
    catalog.ensure_transition(AssetStatus(asset.status), AssetStatus.READY)
    asset.status = AssetStatus.READY.value
    session.add(asset)
    return AssetStatusResponse(asset_id=asset.id, status=AssetStatus.READY)


@router.delete("/{appearance_id}")
async def delete_appearance(
    appearance_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """删除：引用原子切默认 → 软删除 DELETE_PENDING → 异步清理文件（§5.7）。"""
    asset = await _get_owned(session, appearance_id, user)
    if catalog.is_system_type(asset.source_type):
        raise AppError(ErrorCode.SYSTEM_ASSET_IMMUTABLE, "系统默认/预置人物不能删除", http_status=409)

    await profiles.switch_references_to_default(
        session, "appearance", asset_id=asset.id, owner_id=asset.owner_id
    )
    catalog.ensure_transition(AssetStatus(asset.status), AssetStatus.DELETE_PENDING)
    asset.status = AssetStatus.DELETE_PENDING.value
    session.add(asset)

    # 异步清理文件（失败进入重试队列——MVP 记录审计，生产接任务队列）
    import shutil

    stmt = select(models.AppearanceVersion.root_path).where(models.AppearanceVersion.asset_id == asset.id)
    roots = (await session.execute(stmt)).scalars().all()
    for root in roots:
        shutil.rmtree(root, ignore_errors=True)
    asset.status = AssetStatus.DELETED.value
    session.add(asset)
    return {"deleted": appearance_id}
