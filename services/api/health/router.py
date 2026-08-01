"""健康检查路由（§11.3、附录 A.3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import get_settings
from packages.database.engine import get_session
from services.api.health import checks

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def health(session: AsyncSession = Depends(get_session)) -> dict:
    appearance = await checks.check_default_appearance(session)
    voice = await checks.check_default_voice(session)
    liveact = await checks.check_liveact()
    speech = await checks.check_speech()
    settings = get_settings()

    core_ready = appearance["status"] == "ready" and voice["status"] == "ready"
    if not core_ready:
        status = "not_ready" if settings.require_default_assets_ready else "degraded"
    elif liveact["status"] != "ready" or speech["status"] != "ready":
        status = "degraded"
    else:
        status = "ready"

    return {
        "api": "ready",
        "speech": speech["status"],
        "liveact": liveact["status"],
        "default_appearance": appearance["status"],
        "default_voice": voice["status"],
        "catalog": "ready" if core_ready else "not_ready",
        "gpu_busy": False,
        "active_session": None,
        "precision": settings.liveact_precision,
        "status": status,
    }


@router.get("/default-assets")
async def default_assets(session: AsyncSession = Depends(get_session)) -> dict:
    appearance = await checks.check_default_appearance(session)
    voice = await checks.check_default_voice(session)
    return {"appearance": appearance, "voice": voice}


@router.get("/liveact")
async def liveact() -> dict:
    return await checks.check_liveact()


@router.get("/system")
async def system() -> dict:
    """系统资源快照：CPU/内存/磁盘/各 GPU 显存（DEBUG 面板状态区轮询用）。"""
    return await checks.check_system()


@router.get("/speech")
async def speech() -> dict:
    return await checks.check_speech()
