"""FastAPI 主应用：路由注册、异常处理、媒体静态服务、WS 网关挂载。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from packages.config.settings import get_settings
from packages.contracts.errors import AppError, ErrorCode
from packages.database.engine import create_all, init_engine
from packages.logging.logging import get_logger, setup_logging
from packages.metrics.metrics import registry

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    init_engine(settings.database_url)
    await create_all()
    # 启动清扫：上次进程退出时未正常结束的会话已随 WS 全部断开，
    # 统一收尾，避免用户被单活跃会话限制挡在 409。
    from packages.database.engine import session_scope
    from services.api.sessions import service as sessions_service

    async with session_scope() as db:
        swept = await sessions_service.sweep_stale_sessions(db)
    if swept:
        logger.warning("sessions.stale_swept", count=swept)
    missing = settings.validate_provider_keys()
    if missing:
        logger.warning("provider.keys.missing", keys=missing, note="阻塞项见 docs/implementation-plan.md")
    # FlashHead Lite Worker 启动即预热：mock 模式立即 ready；真实模式加载模型（GPU0
    # 单卡装载 + warmup 需 1-3 分钟，避免会话建立后才报"Worker 未预热"）。
    # 健康检查据此反映 warming_up/ready。
    from services.api.sessions.ws import get_manager

    manager = get_manager()
    await manager.worker.warmup()
    logger.info("flashhead.warmed_up", mock=settings.flashhead_mock)
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="YunDollAi API", version="0.1.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled.error", error=str(exc))
        return JSONResponse(
            status_code=500,
            content={"error": {"code": ErrorCode.INTERNAL.value, "message": "服务器内部错误", "detail": {}}},
        )

    from services.api.admin.router import router as admin_router
    from services.api.appearances.router import router as appearances_router
    from services.api.auth.router import router as auth_router
    from services.api.catalog.router import router as catalog_router
    from services.api.health.router import router as health_router
    from services.api.profiles.router import router as profiles_router
    from services.api.sessions.router import router as sessions_router
    from services.api.sessions.ws import router as ws_router
    from services.api.voices.router import router as voices_router

    api_prefix = "/api/v1"
    app.include_router(auth_router, prefix=api_prefix)
    app.include_router(catalog_router, prefix=api_prefix)
    app.include_router(profiles_router, prefix=api_prefix)
    app.include_router(sessions_router, prefix=api_prefix)
    app.include_router(health_router, prefix=api_prefix)
    app.include_router(appearances_router, prefix=api_prefix)
    app.include_router(voices_router, prefix=api_prefix)
    app.include_router(admin_router, prefix=api_prefix)
    app.include_router(ws_router)

    # 媒体静态服务（开发模式；生产由 Caddy 代理并加签名校验）
    settings = get_settings()
    media_root = settings.media_root_path
    media_root.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(media_root)), name="media")

    from services.api.fileserver import mount_file_servers

    mount_file_servers(app)

    @app.get("/api/v1/metrics")
    async def metrics() -> dict:
        return registry.snapshot()

    return app


app = create_app()
