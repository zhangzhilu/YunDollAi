"""会话路由：创建 / 查询 / 取消 / 结束（§11.3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.api import CancelResponse, SessionOut
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import get_session
from services.api import models
from services.api.auth.deps import get_current_user
from services.api.profiles import service as profiles
from services.api.sessions import service as sessions

router = APIRouter(prefix="/sessions", tags=["sessions"])


def _session_out(sess: models.Session) -> SessionOut:
    snapshot = sess.snapshot
    return SessionOut(
        session_id=sess.id,
        user_id=sess.user_id,
        state=sess.state,  # type: ignore[arg-type]
        active_generation_id=sess.active_generation_id,
        snapshot={
            "profile_id": snapshot.profile_id,
            "appearance_asset_id": snapshot.appearance_asset_id,
            "appearance_version": snapshot.appearance_version,
            "voice_asset_id": snapshot.voice_asset_id,
            "voice_version": snapshot.voice_version,
            "provider": snapshot.provider,
            "persona_version": snapshot.persona_version,
            "liveact_model_version": snapshot.liveact_model_version,
        }
        if snapshot
        else {},
        created_at=sess.created_at,
    )


@router.post("", response_model=SessionOut, status_code=201)
async def create_session(
    user: models.User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> SessionOut:
    """创建会话：应用 pending → 锁定不可变资产快照。单用户单活跃会话。"""
    active_id = await profiles.active_session_id(session, user.id)
    if active_id:
        # detail 带现存会话 id：前端可 DELETE 后重试（自愈 StrictMode 竞态/异常残留）
        raise AppError(
            ErrorCode.CONFLICT,
            "已存在活跃会话（第一版限制单活跃会话）",
            detail={"session_id": active_id},
            http_status=409,
        )
    sess = await sessions.create_session(session, user)
    return _session_out(sess)


async def _get_owned_session(session: AsyncSession, session_id: str, user: models.User) -> models.Session:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    stmt = (
        select(models.Session)
        .where(models.Session.id == session_id)
        .options(selectinload(models.Session.snapshot))
    )
    sess = (await session.execute(stmt)).scalar_one_or_none()
    if sess is None or sess.user_id != user.id:
        raise AppError(ErrorCode.SESSION_NOT_FOUND, "会话不存在", http_status=404)
    return sess


@router.get("/{session_id}", response_model=SessionOut)
async def get_session_detail(
    session_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> SessionOut:
    sess = await _get_owned_session(session, session_id, user)
    return _session_out(sess)


@router.post("/{session_id}/cancel", response_model=CancelResponse)
async def cancel_session(
    session_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CancelResponse:
    sess = await _get_owned_session(session, session_id, user)
    cancelled = await sessions.cancel_active(session, sess)
    return CancelResponse(session_id=sess.id, cancelled_generation_id=cancelled)


@router.delete("/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    user: models.User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    sess = await _get_owned_session(session, session_id, user)
    await sessions.end_session(session, sess)
