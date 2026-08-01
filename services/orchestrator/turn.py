"""单轮媒体生产：分段 → TTS → FlashHead → Mux → ffprobe → 通知（§7.3、§9；2026-08-01 引擎切到 FlashHead Lite）。

每个 segment 都是独立 generation；任何步骤前都校验 generation 仍有效，
旧 generation 的媒体立即删除，严禁发送给浏览器（§10.4）。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING

from packages.contracts import events as ev
from packages.contracts.enums import SessionState
from packages.contracts.errors import AppError
from packages.logging.logging import get_logger
from packages.metrics.metrics import measure, registry
from services.flashhead_worker.worker import FlashHeadJob
from services.media.mux import mux_response
from services.media.validate import MediaValidationError, validate_media
from services.speech.emotion import EmotionPlanner
from services.speech.pipeline import TurnPipeline

if TYPE_CHECKING:
    from services.orchestrator.manager import SessionRuntime

logger = get_logger(__name__)


class SegmentMediaProducer:
    def __init__(self, runtime: SessionRuntime, turn_id: str) -> None:
        self.runtime = runtime
        self.turn_id = turn_id
        self.segment_index = 0
        self.emotion_planner = EmotionPlanner()

    async def run(self, user_text: str) -> str:
        rt = self.runtime
        pipeline = TurnPipeline(llm=rt.llm, persona=rt.persona, memory=rt.memory)
        # LLM 分段锚点：段1 = stt_final→首段（≈pipeline 起点），后续段 = 距上一段的分段等待
        self._llm_anchor = time.perf_counter()
        self._seg_llm_ms: float | None = None
        # 2026-08-01 优化（用户报"视频断续+延迟大"）：段间 TTS/FlashHead 并行。
        # 原 on_segment 串行 await self._produce_segment(plan)——TTS(N+1) 必等 FlashHead(N) 完，
        # 浪费 FlashHead 期间 GPU1 闲置（TTS 也跑在 GPU1 Qwen3-TTS）。
        # 现拆分：on_segment 立即返回；TTS 链 + FlashHead 链独立推进——
        #   TTS(N+1) 等 TTS(N) 完（GPU1 共享）→ 与 FlashHead(N)（GPU0）并行
        #   FlashHead(N+1) 等 FlashHead(N) 完（GPU0 锁）+ TTS(N+1) 完
        #   Mux/send(N) 等 FlashHead(N) 完 + Mux/send(N-1) 完（保持 WS 事件顺序）
        self._tts_done: asyncio.Event = asyncio.Event(); self._tts_done.set()
        self._last_send_done: asyncio.Event = asyncio.Event(); self._last_send_done.set()
        self._seg_tasks: list[asyncio.Task] = []

        def _kick_tts_then_fh(plan) -> None:
            now = time.perf_counter()
            self._seg_llm_ms = (now - self._llm_anchor) * 1000
            self._llm_anchor = now
            prev_tts = self._tts_done
            current_tts = asyncio.Event()
            self._tts_done = current_tts
            self._seg_tasks.append(asyncio.create_task(
                self._tts_then_fh(plan, prev_tts, current_tts)
            ))

        async def on_segment(plan) -> None:
            await rt.send(ev.TranscriptAssistant(text=plan.reply, emotion=plan.emotion))
            _kick_tts_then_fh(plan)

        reply = await pipeline.run(
            user_text,
            on_segment,
            should_continue=lambda: rt.active_generation_id is None or not rt._closed,
        )
        # 等所有段处理完（带超时兜底）
        if self._seg_tasks:
            await asyncio.wait(self._seg_tasks, timeout=120)
        if not rt._closed:
            await rt._set_state(SessionState.IDLE, turn_id=self.turn_id)
        return reply

    async def _send_timings(
        self,
        generation_id: str,
        seg_idx: int,  # 2026-08-01 段间 pipeline：传本地副本，与 generation_id 对应
        *,
        tts_ms: float | None,
        tts_first_byte_ms: float | None = None,
        tts_queue_ms: float | None = None,
        flashhead_ms: float | None = None,
        flashhead_queue_ms: float | None = None,
        flashhead_run_ms: float | None = None,
        mux_ms: float | None = None,
        validate_ms: float | None = None,
        rife_ms: float | None = None,
        encode_ms: float | None = None,
        error: str | None = None,
    ) -> None:
        """分段时延分解事件（DEBUG 瀑布图数据源；Network/Browser 段由前端 canplay 补测）。

        成功与失败路径都必发：故障轮次正是瀑布图的排障现场，不许空白（§15.2）。
        2026-08-01 拓扑反转：主字段 `flashhead_ms`，旧 `liveact_ms` 镜像同值保留 30 天回退。
        2026-08-01 加细分：tts_first_byte / tts_queue / flashhead_queue / flashhead_run /
        mux / validate — 用户报"视频断续+延迟大"，用这些字段定位瓶颈。
        """
        rt = self.runtime
        e2e_ms = None
        if error is None and rt._turn_t0 is not None:
            e2e_ms = (time.perf_counter() - rt._turn_t0) * 1000  # 停话→本段 ready 发出
        await rt.send(
            ev.TurnTimings(
                turn_id=self.turn_id,
                generation_id=generation_id,
                segment_index=seg_idx,  # 用本地副本，与 generation_id 对应
                vad_ms=rt._turn_vad_ms,
                stt_ms=rt._turn_stt_ms,
                llm_ms=self._seg_llm_ms,
                tts_ms=tts_ms,
                tts_first_byte_ms=tts_first_byte_ms,
                tts_queue_ms=tts_queue_ms,
                flashhead_ms=flashhead_ms,
                flashhead_queue_ms=flashhead_queue_ms,
                flashhead_run_ms=flashhead_run_ms,
                liveact_ms=flashhead_ms,  # @deprecated 镜像
                rife_ms=rife_ms,
                encode_ms=encode_ms,
                mux_ms=mux_ms,
                validate_ms=validate_ms,
                e2e_ready_ms=e2e_ms,
                error=error,
            )
        )

    async def _tts_then_fh(
        self, plan, prev_tts_done: asyncio.Event, current_tts_done: asyncio.Event,
    ) -> None:
        """一段的 TTS + FlashHead + Mux + send 链。

        2026-08-01 优化（用户报"视频断续+延迟大"）：TTS 串行（GPU1 共享，Qwen3-TTS 模型），
        FlashHead 串行（GPU0 锁），**但 TTS(N+1) 与 FlashHead(N) 并行**——

        时间线（理论）：
          TTS(1):  0────1.7s
          TTS(2):  1.7s──3.4s   (等 TTS(1) 完，与 FlashHead(1) 并行)
          FH(1):   1.7s──3.4s
          FH(2):   3.4s──5.1s   (等 TTS(2) 完 + FH(1) GPU 锁)
          Mux(1):  3.4s──3.5s
          Mux(2):  5.1s──5.2s
          Send(1): 3.5s
          Send(2): 5.2s
        vs 串行：每段 1.7+1.7=3.4s，2 段 6.8s → pipelined 5.2s 省 1.6s/段

        ordering 保持：send(N) 在 send(N-1) 之后（_last_send_done 链）。
        """
        rt = self.runtime
        self.segment_index += 1
        # 2026-08-01 修：捕获本地副本。\`self.segment_index\` 是多 task 共享状态，T(N+1) 的
        # \`+= 1\` 会让 T(N) 后续读 \`self.segment_index\` 拿到错位的值，导致
        # response_XX.mp4 文件名错位（用户复报"只讲最后一句"——T1 写到了
        # response_02.mp4 位置，被 T2 覆盖）。
        seg_idx = self.segment_index
        generation_id = await rt.next_generation_id(seg_idx)
        out_dir = rt.settings.media_root_path / rt.session_id / self.turn_id
        out_dir.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        tts_ms = tts_first_byte_ms = tts_queue_ms = None
        flashhead_ms = flashhead_queue_ms = flashhead_run_ms = None
        mux_ms = validate_ms = None

        try:
            # 1) 等 TTS 链前一段完成（GPU1 共享；并行受限于模型同时只服务一个请求）
            await prev_tts_done.wait()

            # 2) TTS
            t_tts = time.perf_counter()
            audio = await self._synthesize(plan, generation_id)
            tts_ms = (time.perf_counter() - t_tts) * 1000
            tts_first_byte_ms = getattr(audio, "first_byte_ms", None)
            if tts_first_byte_ms is not None and tts_ms is not None and tts_ms > tts_first_byte_ms:
                tts_queue_ms = tts_ms - tts_first_byte_ms
            current_tts_done.set()  # 释放下一段 TTS
            if not rt.is_generation_active(generation_id):
                return self._cleanup(generation_id, audio.wav_path)

            # 3) FlashHead（GPU0 锁在 worker.generate() 内部；本方法与 TTS 链解耦后自然并发）
            job = FlashHeadJob(
                reference_image=Path(rt.snapshot["reference_image_path"]),
                tts_wav=audio.wav_path,
                prompt=self.emotion_planner.liveact_prompt(plan),
                session_id=rt.session_id,
                turn_id=self.turn_id,
                generation_id=generation_id,
                out_dir=out_dir,
                timeout_s=rt.settings.flashhead_job_timeout_seconds,
                fps=rt.settings.flashhead_fps,
                size=rt.settings.flashhead_size,
            )
            t_fh_post = time.perf_counter()
            result = await rt.worker.generate(job)
            t_fh_done = time.perf_counter()
            fh_total_ms = (t_fh_done - t_fh_post) * 1000
            if result.status == "success" and result.video_no_audio is not None:
                worker_run_ms = result.metrics.get("flashhead_ms")
                if isinstance(worker_run_ms, (int, float)) and worker_run_ms > 0:
                    flashhead_run_ms = float(worker_run_ms)
                    flashhead_ms = flashhead_run_ms
                    flashhead_queue_ms = max(0.0, fh_total_ms - flashhead_run_ms)
                else:
                    flashhead_ms = fh_total_ms
                    flashhead_run_ms = fh_total_ms
                    flashhead_queue_ms = 0.0
            if result.status != "success" or result.video_no_audio is None:
                if result.status == "cancelled":
                    return
                logger.warning(
                    "flashhead.failed", generation=generation_id, status=result.status, error=result.error_code
                )
                await self._send_timings(generation_id, seg_idx,
                    tts_ms=tts_ms,
                    tts_first_byte_ms=tts_first_byte_ms,
                    tts_queue_ms=tts_queue_ms,
                    flashhead_ms=flashhead_ms,
                    flashhead_queue_ms=flashhead_queue_ms,
                    flashhead_run_ms=flashhead_run_ms,
                    rife_ms=result.metrics.get("rife_ms") or None,
                    error=result.error_code or f"FLASHHEAD_{result.status.upper()}",
                )
                return
            if not rt.is_generation_active(generation_id):
                return self._cleanup(generation_id, result.video_no_audio)
            registry.observe_latency("flashhead_ms", flashhead_ms or 0)

            # 4) Mux
            t0 = time.perf_counter()
            response_mp4 = out_dir / f"response_{seg_idx:02d}.mp4"
            await mux_response(result.video_no_audio, audio.wav_path, response_mp4)
            mux_ms = (time.perf_counter() - t0) * 1000
            registry.observe_latency("mux_ms", mux_ms)

            # 5) ffprobe 校验
            t0 = time.perf_counter()
            try:
                report = await validate_media(response_mp4, expected_fps=float(rt.settings.flashhead_fps))
            except MediaValidationError as exc:
                registry.incr("segment_dropped_total")
                logger.error("media.validate.failed", generation=generation_id, errors=exc.report.errors)
                response_mp4.unlink(missing_ok=True)
                await self._send_timings(generation_id, seg_idx,
                    tts_ms=tts_ms, tts_first_byte_ms=tts_first_byte_ms, tts_queue_ms=tts_queue_ms,
                    flashhead_ms=flashhead_ms, flashhead_queue_ms=flashhead_queue_ms, flashhead_run_ms=flashhead_run_ms,
                    mux_ms=mux_ms, rife_ms=result.metrics.get("rife_ms") or None,
                    encode_ms=mux_ms + (time.perf_counter() - t0) * 1000,
                    error="MEDIA_VALIDATE_FAILED",
                )
                return
            validate_ms = (time.perf_counter() - t0) * 1000
            registry.observe_latency("validate_ms", validate_ms)

            # 6) 等上一段 send 完，保证 WS 事件顺序
            await self._last_send_done.wait()

            if not rt.is_generation_active(generation_id):
                return self._cleanup(generation_id, response_mp4)
            await rt._set_state(SessionState.SPEAKING, turn_id=self.turn_id)
            await rt.send(
                ev.ResponseVideoReady(
                    generation_id=generation_id,
                    turn_id=self.turn_id,
                    url=f"/media/{rt.session_id}/{self.turn_id}/{response_mp4.name}",
                    duration_ms=int(report.duration_audio_ms),
                    emotion=plan.emotion,
                )
            )
            self._last_send_done = asyncio.Event()  # 下一段 send 需等本段
            self._last_send_done.set()
            rt._ready_sent_at[generation_id] = time.perf_counter()
            await self._send_timings(generation_id, seg_idx,
                tts_ms=tts_ms, tts_first_byte_ms=tts_first_byte_ms, tts_queue_ms=tts_queue_ms,
                flashhead_ms=flashhead_ms, flashhead_queue_ms=flashhead_queue_ms, flashhead_run_ms=flashhead_run_ms,
                mux_ms=mux_ms, validate_ms=validate_ms,
                rife_ms=result.metrics.get("rife_ms") or None,
                encode_ms=mux_ms + validate_ms,
            )
            if seg_idx == 1 and rt._turn_t0 is not None:
                registry.observe_latency("first_segment_ms", (time.perf_counter() - rt._turn_t0) * 1000)
            logger.info(
                "segment.ready",
                generation=generation_id,
                total_ms=(time.perf_counter() - started) * 1000,
                duration_ms=report.duration_audio_ms,
            )
        except AppError as exc:
            logger.warning("segment.app_error", generation=generation_id, code=exc.code.value)
        except Exception:
            logger.exception("segment.failed", generation=generation_id)
            raise

    # _produce_segment 旧版保留作 fallback（直接同步链）——正常路径走 _tts_then_fh
    async def _produce_segment(self, plan) -> None:
        """fallback 同步链版本（不再被 run() 调用，保留以备调试）。"""
        prev_tts = asyncio.Event(); prev_tts.set()
        cur_tts = asyncio.Event()
        await self._tts_then_fh(plan, prev_tts, cur_tts)

    async def _synthesize(self, plan, generation_id: str):
        """TTS 失败回退：允许时使用备用默认声音并显式提示（禁止静默换声）。"""
        rt = self.runtime
        voice_id = rt.snapshot.get("provider_voice_id") or "mock_voice_default_01"
        try:
            with measure("tts_ms"):
                return await rt.tts.synthesize(plan.reply, voice_id, plan.emotion.value, generation_id)
        except Exception as exc:
            if not rt.settings.allow_custom_voice_fallback:
                raise
            logger.warning("tts.fallback", generation=generation_id, error=str(exc))
            await rt.send(
                ev.AssetFallback(
                    asset_type="voice",
                    from_asset_id=rt.snapshot["voice_asset_id"],
                    to_asset_id=rt.settings.system_fallback_voice_id,
                    reason="provider_unavailable",
                )
            )
            return await rt.tts.synthesize(
                plan.reply, "mock_voice_fallback_01", plan.emotion.value, generation_id
            )

    def _cleanup(self, generation_id: str, *paths: Path) -> None:
        """旧 generation 媒体立即删除，严禁回流（§10.4）。"""
        for path in paths:
            path.unlink(missing_ok=True)
        logger.info("generation.discarded", generation=generation_id)
