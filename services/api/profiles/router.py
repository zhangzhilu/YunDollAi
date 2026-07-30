"""角色配置路由：查询 / 原子选择 / pending 应用 / 组合预览（§11.3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.api import (
    CharacterProfileOut,
    CombinationPreviewRequest,
    CombinationPreviewResponse,
    SelectionRequest,
    SelectionResponse,
)
from packages.database.engine import get_session
from services.api import models
from services.api.auth.deps import get_current_user
from services.api.profiles import service as profiles

router = APIRouter(prefix="/me/character-profile", tags=["profiles"])


@router.get("", response_model=CharacterProfileOut)
async def get_profile(
    user: models.User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> CharacterProfileOut:
    profile = await profiles.get_or_create_profile(session, user)
    return profiles.profile_to_out(profile)


@router.put("/selection", response_model=SelectionResponse)
async def put_selection(
    body: SelectionRequest,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> SelectionResponse:
    """原子选择：同事务校验人物+声音，任一失败整体回滚；活跃会话写 pending。"""
    profile, applied = await profiles.update_selection(
        session, user, body.appearance_asset_id, body.voice_asset_id, body.apply_mode
    )
    return SelectionResponse(profile=profiles.profile_to_out(profile), applied=applied)


@router.post("/apply-pending", response_model=CharacterProfileOut)
async def apply_pending(
    user: models.User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> CharacterProfileOut:
    profile = await profiles.apply_pending(session, user)
    return profiles.profile_to_out(profile)


@router.post("/combination-preview", response_model=CombinationPreviewResponse)
async def combination_preview(
    body: CombinationPreviewRequest,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CombinationPreviewResponse:
    """按需生成组合预览（缓存键：appearance_version+voice_version+text_hash+model_version）。"""
    from services.media.preview import request_combination_preview

    return await request_combination_preview(session, user, body)
