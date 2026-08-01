"""WebSocket 网关：/ws/v1/sessions/{session_id}（§7.2、§11.4）。

上行：二进制 PCM（16kHz int16 mono）+ JSON 控制（input.cancel）；
下行：packages/contracts/events 定义的 ServerEvent。
"""

from __future__ import annotations

import contextlib
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from packages.config.settings import get_settings
from packages.contracts import events as ev
from packages.database.engine import session_scope
from packages.logging.logging import get_logger
from services.api import models
from services.api.auth import security
from services.api.sessions import service as sessions
from services.orchestrator.manager import OrchestratorManager

logger = get_logger(__name__)
router = APIRouter()

_manager: OrchestratorManager | None = None


def get_manager() -> OrchestratorManager:
    """惰性初始化全局 Orchestrator（Worker 单例：GPU 锁进程内唯一）。"""
    global _manager
    if _manager is None:
        from services.flashhead_worker.worker import create_worker

        settings = get_settings()
        worker = create_worker(settings)
        _manager = OrchestratorManager(settings, worker)
    return _manager


@router.websocket("/ws/v1/sessions/{session_id}")
async def session_ws(websocket: WebSocket, session_id: str) -> None:
    settings = get_settings()

    # ---- 认证与会话归属 ----
    token = websocket.query_params.get("token", "")
    try:
        payload = security.decode_token(token, "access")
    except Exception:
        await websocket.close(code=4401)
        return
    user_id = payload["sub"]

    async with session_scope() as db:
        sess = await db.get(models.Session, session_id)
        if sess is None or sess.user_id != user_id or sess.ended:
            await websocket.close(code=4404)
            return
        stmt = select(models.SessionAssetSnapshot).where(models.SessionAssetSnapshot.session_id == session_id)
        snapshot_row = (await db.execute(stmt)).scalar_one()
        snapshot = {
            "appearance_asset_id": snapshot_row.appearance_asset_id,
            "appearance_version": snapshot_row.appearance_version,
            "reference_image_path": snapshot_row.reference_image_path,
            "voice_asset_id": snapshot_row.voice_asset_id,
            "voice_version": snapshot_row.voice_version,
            "provider": snapshot_row.provider,
            "provider_voice_id": snapshot_row.provider_voice_id,
            "persona_version": snapshot_row.persona_version,
            "persona_config": dict(snapshot_row.persona_config or {}),
            "liveact_model_version": snapshot_row.liveact_model_version,
        }

    await websocket.accept()
    logger.info("ws.connected", session=session_id, user=user_id)

    # ---- 建立运行时 ----
    from services.speech.llm import LLMConfig, create_llm_provider
    from services.speech.stt import STTConfig, create_stt_provider
    from services.voice.providers import create_tts_provider

    ws_alive = True

    async def send(event: ev.WsEventBase) -> None:
        # 连接关闭后迟到的下行事件（Turn 任务尾声/状态变更）直接丢弃（§10.4），
        # 不能让 send-after-close 的 RuntimeError 炸 ASGI 日志。
        if not ws_alive:
            return
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_text(event.model_dump_json())

    manager = get_manager()
    runtime = await manager.create(
        session_id=session_id,
        snapshot=snapshot,
        send=send,
        stt=create_stt_provider(
            STTConfig(
                provider=settings.stt_provider,
                language=settings.stt_language,
                base_url=settings.stt_base_url,
                api_key=settings.stt_api_key,
            )
        ),
        llm=create_llm_provider(
            LLMConfig(
                provider=settings.llm_provider,
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                temperature=settings.llm_temperature,
                reasoning_effort=settings.llm_reasoning_effort,
            )
        ),
        tts=create_tts_provider(
            settings.tts_provider,
            settings.tts_base_url,
            settings.tts_api_key,
            settings.tts_model,
            settings.media_root_path,
        ),
    )

    # ---- 消息循环 ----
    try:
        while True:
            message = await websocket.receive()
            if message.get("bytes") is not None:
                await runtime.handle_pcm(message["bytes"])
            elif message.get("text") is not None:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                if data.get("type") == "input.cancel":
                    await runtime.cancel()
                elif data.get("type") == "input.ready":
                    await runtime.handle_client_ready(str(data.get("generation_id", "")))
            elif message.get("type") == "websocket.disconnect":
                break
    except WebSocketDisconnect:
        pass
    finally:
        ws_alive = False
        await manager.remove(session_id)
        async with session_scope() as db:
            sess = await db.get(models.Session, session_id)
            if sess is not None and not sess.ended:
                await sessions.end_session(db, sess)
        logger.info("ws.closed", session=session_id)
