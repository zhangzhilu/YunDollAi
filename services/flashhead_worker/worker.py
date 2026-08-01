"""FlashHead Worker：Avatar 出片任务封装（§8.2、§8.3）。

真实模式经 HTTP 调用常驻 `services/flashhead_worker/server.py`（端口 10099，模型常驻 +
启动预热，禁止每请求冷启动）；mock 模式生成与目标规格一致的占位无声视频
（dev/test 专用，禁止冒充真实生成）。

设计要点（参照旧 `liveact_worker/worker.py` 但路径参数语义变了）：
- server.py 接收 `out_path`（不再是 out_dir；FlashHead Lite 串行单 job，写固定文件即可）
- server 块边界是「job 间」（Lite 串行），所以取消路径改为「入队前/入队后两阶段」
- 取消语义：generation_id 已知 → 直接进入生成路径时短路；超时则把 generation_id 加入
  server 端 _cancel_set 让下一个块跳过
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from packages.config.settings import Settings
from packages.contracts.errors import AppError, ErrorCode
from packages.logging.logging import get_logger

logger = get_logger(__name__)


@dataclass
class FlashHeadJob:
    reference_image: Path
    tts_wav: Path
    prompt: str
    session_id: str
    turn_id: str
    generation_id: str
    out_dir: Path
    timeout_s: int = 180
    # Lite 默认 25fps × 512×512（与旧 416×720 / 24fps 不一致；上层 mux 时会处理对齐）
    fps: int = 25
    size: str = "512*512"
    # 2026-08-01 段间 pipeline 优化后，orchestrator 显式传入 seg_idx（避免读
    # 共享 self.segment_index 读到错位的值，导致 no_audio 文件名错乱）
    seg_idx: int = 0


@dataclass
class FlashHeadResult:
    status: str  # success / cancelled / timeout / failed
    video_no_audio: Path | None = None
    error_code: str | None = None
    metrics: dict = field(default_factory=dict)


class FlashHeadWorker:
    """单活跃任务 Worker：asyncio 锁保证并发上限 1（多进程部署时由 Redis 锁加固）。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()
        self._cancel_flags: dict[str, asyncio.Event] = {}
        self._background_tasks: set[asyncio.Task] = set()
        self._warmed_up = False

    @property
    def gpu_busy(self) -> bool:
        return self._lock.locked()

    async def warmup(self) -> None:
        """模型常驻预热；mock 模式立即 ready。健康检查只在预热完成后返回 ready。"""
        if self.settings.flashhead_mock:
            self._warmed_up = True
            self._write_heartbeat()
            return
        await self._real_warmup()
        self._warmed_up = True
        self._write_heartbeat()

    async def _real_warmup(self) -> None:
        """轮询常驻服务 /health 直到 ready（模型装载 + warmup 需数分钟）。"""
        import httpx

        url = f"{self.settings.flashhead_server_url}/health"
        deadline = time.perf_counter() + self.settings.flashhead_warmup_timeout_seconds
        last = "unreachable"
        async with httpx.AsyncClient(timeout=10) as client:
            while time.perf_counter() < deadline:
                try:
                    resp = await client.get(url)
                    state = resp.json().get("status", "unknown")
                    last = f"{state} {resp.json().get('error', '')}".strip()
                    if state in ("ready", "busy"):
                        logger.info("flashhead.server.ready", url=url)
                        return
                    if state == "error":
                        raise AppError(
                            ErrorCode.INTERNAL,
                            f"FlashHead 服务错误: {last}",
                            http_status=503,
                        )
                except httpx.HTTPError:
                    last = "unreachable"
                await asyncio.sleep(self.settings.flashhead_warmup_poll_seconds)
        raise AppError(
            ErrorCode.INTERNAL,
            f"FlashHead 服务预热超时（{self.settings.flashhead_warmup_timeout_seconds}s）: {last}",
            http_status=503,
        )

    def request_cancel(self, generation_id: str) -> None:
        flag = self._cancel_flags.get(generation_id)
        if flag:
            flag.set()
        if not self.settings.flashhead_mock:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self._post_cancel(generation_id))
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
            except RuntimeError:
                pass

    async def _post_cancel(self, generation_id: str) -> None:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(
                    f"{self.settings.flashhead_server_url}/cancel",
                    json={"job_id": generation_id},
                )
        except httpx.HTTPError as exc:
            logger.warning("flashhead.cancel.post_failed", generation=generation_id, error=str(exc))

    async def generate(self, job: FlashHeadJob) -> FlashHeadResult:
        if not self._warmed_up:
            raise AppError(
                ErrorCode.SESSION_STATE_INVALID, "FlashHead Worker 未预热", http_status=503
            )
        if self._lock.locked():
            raise AppError(ErrorCode.GPU_BUSY, "已有活跃生成任务", http_status=409)

        cancel_flag = asyncio.Event()
        self._cancel_flags[job.generation_id] = cancel_flag
        started = time.perf_counter()
        try:
            async with self._lock:
                if cancel_flag.is_set():
                    return FlashHeadResult(status="cancelled", error_code="GENERATION_CANCELLED")
                if self.settings.flashhead_mock:
                    return await self._mock_generate(job, cancel_flag, started)
                return await self._real_generate(job, cancel_flag, started)
        finally:
            self._cancel_flags.pop(job.generation_id, None)

    # ---- mock 实现 ----

    async def _mock_generate(
        self, job: FlashHeadJob, cancel_flag: asyncio.Event, started: float
    ) -> FlashHeadResult:
        """Lite 规格的占位视频（512×512 / 25fps）。"""
        out = job.out_dir / f"{job.generation_id}_no_audio.mp4"
        duration = _wav_seconds(job.tts_wav)
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            "25",
            "-t",
            str(duration),
            "-i",
            str(job.reference_image),
            "-vf",
            "scale=512:512,zoompan=z='1+0.02*sin(2*PI*on/25)':d=1:"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=512x512:fps=25,format=yuv420p",
            "-c:v",
            "libx264",
            "-an",
            str(out),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=job.timeout_s)
        except TimeoutError:
            proc.kill()
            return FlashHeadResult(status="timeout", error_code="GENERATION_TIMEOUT")
        if cancel_flag.is_set():
            out.unlink(missing_ok=True)
            return FlashHeadResult(status="cancelled", error_code="GENERATION_CANCELLED")
        if proc.returncode != 0:
            return FlashHeadResult(
                status="failed",
                error_code="MOCK_ENCODE_FAILED",
                metrics={"stderr": stderr.decode()[-300:]},
            )
        elapsed = time.perf_counter() - started
        return FlashHeadResult(
            status="success",
            video_no_audio=out,
            metrics={
                "flashhead_ms": elapsed * 1000,
                "media_duration_s": duration,
                "rtf": elapsed / max(duration, 0.01),
                "mode": "mock",
            },
        )

    # ---- 真实实现 ----

    async def _real_generate(
        self, job: FlashHeadJob, cancel_flag: asyncio.Event, started: float
    ) -> FlashHeadResult:
        """POST 常驻服务 /generate；请求体内的 out_path 由 server 端指定。"""
        import httpx

        settings = self.settings
        job.out_dir.mkdir(parents=True, exist_ok=True)
        out_path = job.out_dir / f"{job.generation_id}_no_audio.mp4"
        url = f"{settings.flashhead_server_url}/generate"
        payload = {
            "job_id": job.generation_id,
            "session_id": job.session_id,
            "turn_id": job.turn_id,
            "generation_id": job.generation_id,
            "image": str(job.reference_image),
            "audio": str(job.tts_wav),
            "prompt": job.prompt,
            "out_path": str(out_path),
            "timeout_s": float(job.timeout_s),
        }
        try:
            async with httpx.AsyncClient(timeout=job.timeout_s + 60) as client:
                resp = await client.post(url, json=payload)
        except httpx.HTTPError as exc:
            return FlashHeadResult(
                status="failed",
                error_code="FLASHHEAD_UNREACHABLE",
                metrics={"error": str(exc)[-300:]},
            )
        if cancel_flag.is_set():
            return FlashHeadResult(status="cancelled", error_code="GENERATION_CANCELLED")
        if resp.status_code == 409:
            return FlashHeadResult(
                status="failed", error_code="GPU_BUSY", metrics={"error": resp.text[-300:]}
            )
        if resp.status_code != 200:
            return FlashHeadResult(
                status="failed",
                error_code="FLASHHEAD_FAILED",
                metrics={"error": f"http {resp.status_code}: {resp.text[-300:]}"},
            )
        body = resp.json()
        elapsed = time.perf_counter() - started
        status = body.get("status", "failed")
        video = Path(body["video_path"]) if body.get("video_path") else None
        metrics = dict(body.get("metrics") or {})
        metrics["flashhead_ms"] = metrics.get("flashhead_ms", elapsed * 1000)
        if status == "success" and (video is None or not video.exists()):
            status, video = "failed", None
            metrics["error"] = "server reported success but video file missing"
        error_code = {
            "success": None,
            "cancelled": "GENERATION_CANCELLED",
            "timeout": "GENERATION_TIMEOUT",
        }.get(status, "FLASHHEAD_FAILED")
        return FlashHeadResult(
            status=status, video_no_audio=video, error_code=error_code, metrics=metrics
        )

    def _write_heartbeat(self) -> None:
        heartbeat = Path("data/cache/flashhead_heartbeat.json")
        heartbeat.parent.mkdir(parents=True, exist_ok=True)
        heartbeat.write_text(
            json.dumps(
                {
                    "warmed_up": self._warmed_up,
                    "model_type": self.settings.flashhead_model_type,
                    "mock": self.settings.flashhead_mock,
                    "ts": time.time(),
                }
            )
        )


def _wav_seconds(path: Path) -> float:
    import wave

    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def create_worker(settings: Settings) -> FlashHeadWorker:
    return FlashHeadWorker(settings)
