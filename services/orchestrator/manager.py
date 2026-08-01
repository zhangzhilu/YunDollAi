"""Orchestrator 管理器：每个活跃会话一个 SessionRuntime。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from packages.config.settings import Settings
from packages.contracts import events as ev
from packages.contracts.enums import SessionState
from packages.logging.logging import get_logger
from packages.metrics.metrics import registry
from services.flashhead_worker.worker import FlashHeadWorker
from services.speech.llm import ConversationMemory, LLMProvider, Persona
from services.speech.stt import STTProvider
from services.speech.vad import BaseVad, VadConfig, VadEvent, create_vad
from services.voice.providers import TTSProvider

logger = get_logger(__name__)

# 预滚缓冲（pre-roll）：VAD 从静音到判"发言开始"需要 min_speech_ms 起爆窗 +
# 能量斜坡（实测 120-400ms），此期间若直接把 PCM 丢弃，句首音节永远到不了
# ASR（转写总是少开头）。未发言期间持续缓存最近 600ms 音频，发言触发时先灌
# 给 STT 再续流。
PREROLL_BYTES = 16_000 * 2 * 600 // 1000  # 600ms × 16kHz int16 mono

EventSender = Callable[[ev.WsEventBase], Awaitable[None]]


class SessionRuntime:
    """单会话运行时：VAD → STT → Turn 任务编排 + generation 纪律。"""

    def __init__(
        self,
        session_id: str,
        snapshot: dict,
        send: EventSender,
        settings: Settings,
        stt: STTProvider,
        llm: LLMProvider,
        tts: TTSProvider,
        worker: FlashHeadWorker,
    ) -> None:
        self.session_id = session_id
        self.snapshot = snapshot
        self.send = send
        self.settings = settings
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.worker = worker

        self.state = SessionState.IDLE
        self.turn_seq = 0
        self.active_generation_id: str | None = None  # 旧：单活跃判断；2026-08-01 改用 _turn_invalidated
        self._turn_invalidated: bool = False  # 当前 turn 是否被 invalidate（多 gen 共享）
        self._turn_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.memory = ConversationMemory()
        self.persona = Persona(
            **{
                k: v
                for k, v in (snapshot.get("persona_config") or {}).items()
                if k in Persona.__dataclass_fields__
            }
        )
        self.vad: BaseVad = create_vad(VadConfig(), self._on_vad_event, prefer_silero=False)
        self._stt_started = False
        self._preroll = bytearray()  # VAD 触发前的滚动音频（防句首被裁）
        self._closed = False
        # 时延观测锚点（§15.2）：停话时刻 / 本轮起点 / 各 generation ready 发送时刻
        self._speech_stopped_at: float | None = None
        self._turn_t0: float | None = None
        self._ready_sent_at: dict[str, float] = {}
        # DEBUG 瀑布图锚点：本轮 VAD 判定窗 / STT 耗时（TurnTimings 事件字段）
        self._turn_vad_ms: float | None = None
        self._turn_stt_ms: float | None = None

    # ---- 入口 ----

    async def start(self) -> None:
        await self.send(
            ev.SessionProfileSnapshot(
                appearance_asset_id=self.snapshot["appearance_asset_id"],
                voice_asset_id=self.snapshot["voice_asset_id"],
            )
        )
        await self._set_state(SessionState.IDLE)

    async def handle_pcm(self, pcm: bytes) -> None:
        if self._closed:
            return
        if not self._stt_started:
            await self.stt.start(self._on_transcript)
            self._stt_started = True
        self.vad.feed(pcm)
        if self.vad._in_speech:
            if self._preroll:
                # 发言触发：先把触发前的预滚音频灌给 STT（保住句首），再续当前块
                await self.stt.feed(bytes(self._preroll))
                self._preroll.clear()
            await self.stt.feed(pcm)
        else:
            # 未发言：只进预滚缓冲（环形，只保留最近 600ms）
            self._preroll.extend(pcm)
            if len(self._preroll) > PREROLL_BYTES:
                del self._preroll[: len(self._preroll) - PREROLL_BYTES]

    async def cancel(self) -> None:
        """用户打断：当前 generation 失效 + 取消任务 + 切回 LISTENING（§10.4）。"""
        async with self._lock:
            await self._invalidate_generation(reason="user_interrupt")
            await self._set_state(SessionState.INTERRUPTED)
            await self._set_state(SessionState.LISTENING)

    async def close(self) -> None:
        self._closed = True
        await self._invalidate_generation(reason="session_close")
        await self.stt.close()
        self.vad.reset()
        self._preroll.clear()

    # ---- VAD / STT 回调 ----

    def _on_vad_event(self, event: VadEvent) -> None:
        asyncio.get_event_loop().create_task(self._handle_vad_event(event))

    async def _handle_vad_event(self, event: VadEvent) -> None:
        if event is VadEvent.SPEECH_STARTED:
            registry.observe_latency("interrupt_stop_ms", 0)  # 前端即时停止由客户端测量上报
            if self.state in {SessionState.SPEAKING, SessionState.PREPARING, SessionState.READY}:
                await self.cancel()  # 打断旧回答
            await self._set_state(SessionState.LISTENING)
        elif event is VadEvent.SPEECH_STOPPED:
            self._speech_stopped_at = time.perf_counter()
            self._turn_vad_ms = float(self.vad.last_silence_ms)
            registry.observe_latency("vad_end_ms", self.vad.last_silence_ms)
            await self.stt.finish()
            await self._set_state(SessionState.ACKNOWLEDGING)

    async def _on_transcript(self, text: str, is_final: bool) -> None:
        if self._closed:
            return
        if not is_final:
            await self.send(ev.TranscriptUserPartial(text=text))
            return
        if self._speech_stopped_at is not None:
            self._turn_stt_ms = (time.perf_counter() - self._speech_stopped_at) * 1000
            registry.observe_latency("stt_final_ms", self._turn_stt_ms)
        await self.send(ev.TranscriptUserFinal(text=text))
        self._stt_started = False
        await self._launch_turn(text)

    # ---- Turn 编排 ----

    async def _launch_turn(self, user_text: str) -> None:
        async with self._lock:
            await self._invalidate_generation(reason="new_turn")
            self.turn_seq += 1
            self._turn_invalidated = False  # 新 turn 重置标志
            turn_id = f"turn_{self.turn_seq:03d}"
            self._turn_t0 = self._speech_stopped_at  # E2E 起点：停话时刻
            # 新一轮的第一个 generation 在 turn 任务内逐段创建
            self._turn_task = asyncio.create_task(self._run_turn(turn_id, user_text))

    async def handle_client_ready(self, generation_id: str) -> None:
        """客户端回报回答视频 canplay：观测 client_canplay_ms（§15.2）。"""
        sent_at = self._ready_sent_at.pop(generation_id, None)
        if sent_at is not None:
            registry.observe_latency("client_canplay_ms", (time.perf_counter() - sent_at) * 1000)

    async def _run_turn(self, turn_id: str, user_text: str) -> None:
        """LLM 分段 → 逐段 TTS → FlashHead → Mux → 校验 → 通知（每步校验 generation 有效性）。"""
        from services.orchestrator.turn import SegmentMediaProducer

        await self._set_state(SessionState.PREPARING, turn_id=turn_id)
        producer = SegmentMediaProducer(self, turn_id)
        try:
            reply = await producer.run(user_text)
        except asyncio.CancelledError:
            logger.info("turn.cancelled", session=self.session_id, turn=turn_id)
            return
        except Exception as exc:
            logger.exception("turn.failed", session=self.session_id, error=str(exc))
            await self.send(ev.ErrorEvent(code="TURN_FAILED", message="本轮回答生成失败，请重试"))
            await self._set_state(SessionState.ERROR, turn_id=turn_id)
            await self._set_state(SessionState.IDLE, turn_id=turn_id)
            return
        logger.info("turn.done", session=self.session_id, turn=turn_id, reply_len=len(reply))

    async def next_generation_id(self, segment_index: int) -> str:
        async with self._lock:
            generation_id = f"generation_{self.turn_seq:03d}_{segment_index:02d}"
            self.active_generation_id = generation_id
            return generation_id

    def is_generation_active(self, generation_id: str) -> bool:
        """判断 generation 是否仍需处理（用于 cancel 检查点）。

        2026-08-01 段间 pipeline 后多 generation 并行活跃，不能再用单 active_generation_id
        判断。改为"当前 turn 未被 invalidate 且 session 未关闭"——任一 generation
        都共享此标志。
        """
        return not self._closed and not self._turn_invalidated

    async def _invalidate_generation(self, reason: str) -> None:
        # 2026-08-01 段间 pipeline：多 generation 并行活跃，invalidate 整个 turn（所有 gen）
        # 而不仅是"当前 active_gen_id"。worker.request_cancel 只对 latest 有效，
        # 实际取消靠 worker 端 lock + segment 完事后 is_generation_active 返 False 自然清理。
        self._turn_invalidated = True
        old = self.active_generation_id
        self.active_generation_id = None
        if old:
            self.worker.request_cancel(old)
            await self.send(ev.ResponseCancelled(generation_id=old))
            registry.incr("generation_cancelled_total")
        if self._turn_task and not self._turn_task.done():
            self._turn_task.cancel()
            self._turn_task = None
        logger.info("generation.invalidated", session=self.session_id, generation=old, reason=reason)

    async def _set_state(self, state: SessionState, turn_id: str | None = None) -> None:
        self.state = state
        await self.send(ev.StateChanged(state=state, turn_id=turn_id))


class OrchestratorManager:
    """进程内会话运行时注册表（MVP 单 API 进程；多进程时迁移 Redis 状态）。"""

    def __init__(self, settings: Settings, worker: FlashHeadWorker) -> None:
        self.settings = settings
        self.worker = worker
        self._runtimes: dict[str, SessionRuntime] = {}

    def get(self, session_id: str) -> SessionRuntime | None:
        return self._runtimes.get(session_id)

    async def create(
        self,
        session_id: str,
        snapshot: dict,
        send: EventSender,
        stt: STTProvider,
        llm: LLMProvider,
        tts: TTSProvider,
    ) -> SessionRuntime:
        runtime = SessionRuntime(
            session_id=session_id,
            snapshot=snapshot,
            send=send,
            settings=self.settings,
            stt=stt,
            llm=llm,
            tts=tts,
            worker=self.worker,
        )
        self._runtimes[session_id] = runtime
        await runtime.start()
        return runtime

    async def remove(self, session_id: str) -> None:
        runtime = self._runtimes.pop(session_id, None)
        if runtime:
            await runtime.close()

    def media_dir(self, session_id: str, turn_id: str) -> Path:
        path = self.settings.media_root_path / session_id / turn_id
        path.mkdir(parents=True, exist_ok=True)
        return path
