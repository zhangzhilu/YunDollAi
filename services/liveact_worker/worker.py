"""LiveAct Worker：Avatar 出片任务封装（§8.2、§8.3）。

真实模式经 HTTP 调用常驻 liveact_server（127.0.0.1 端口模式，模型常驻 +
启动预热，禁止按请求冷启动）；mock 模式生成与目标规格一致的占位无声视频
（dev/test 专用，禁止冒充真实生成）。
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
class LiveActJob:
    reference_image: Path  # 会话快照锁定的标准化图片
    tts_wav: Path  # 会话快照锁定声音生成的短句 WAV（禁止后续替换）
    prompt: str  # 表情与小幅动作提示
    session_id: str
    turn_id: str
    generation_id: str
    out_dir: Path
    timeout_s: int = 180
    precision: str = "fp8"


@dataclass
class LiveActResult:
    status: str  # success / cancelled / timeout / failed
    video_no_audio: Path | None = None
    error_code: str | None = None
    metrics: dict = field(default_factory=dict)


class LiveActWorker:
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
        if self.settings.liveact_mock:
            self._warmed_up = True
            self._write_heartbeat()
            return
        await self._real_warmup()
        self._warmed_up = True
        self._write_heartbeat()

    async def _real_warmup(self) -> None:
        """轮询常驻服务 /health 直到 ready（模型装载 + torch.compile 预热需数分钟）。"""
        import httpx

        url = f"{self.settings.liveact_server_url}/health"
        deadline = time.perf_counter() + self.settings.liveact_warmup_timeout_seconds
        last = "unreachable"
        async with httpx.AsyncClient(timeout=10) as client:
            while time.perf_counter() < deadline:
                try:
                    resp = await client.get(url)
                    state = resp.json().get("status", "unknown")
                    last = f"{state} {resp.json().get('error', '')}".strip()
                    if state in ("ready", "busy"):  # busy = 服务已就绪仅任务在跑
                        logger.info("liveact.server.ready", url=url)
                        return
                    if state == "error":
                        raise AppError(ErrorCode.INTERNAL, f"LiveAct 服务装载失败: {last}", http_status=503)
                except httpx.HTTPError:
                    last = "unreachable"
                await asyncio.sleep(self.settings.liveact_warmup_poll_seconds)
        raise AppError(
            ErrorCode.INTERNAL,
            f"LiveAct 服务预热超时（{self.settings.liveact_warmup_timeout_seconds}s）: {last}",
            http_status=503,
        )

    def request_cancel(self, generation_id: str) -> None:
        flag = self._cancel_flags.get(generation_id)
        if flag:
            flag.set()
        if not self.settings.liveact_mock:
            try:  # 通知常驻服务取消（块边界生效）；网络失败不影响本地取消语义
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
                    f"{self.settings.liveact_server_url}/cancel", json={"job_id": generation_id}
                )
        except httpx.HTTPError as exc:
            logger.warning("liveact.cancel.post_failed", generation=generation_id, error=str(exc))

    async def generate(self, job: LiveActJob) -> LiveActResult:
        if not self._warmed_up:
            raise AppError(ErrorCode.SESSION_STATE_INVALID, "LiveAct Worker 未预热", http_status=503)
        if self._lock.locked():
            # 一张 GPU 只允许一个活跃生成任务
            raise AppError(ErrorCode.GPU_BUSY, "已有活跃生成任务", http_status=409)

        cancel_flag = asyncio.Event()
        self._cancel_flags[job.generation_id] = cancel_flag
        started = time.perf_counter()
        try:
            async with self._lock:
                if cancel_flag.is_set():
                    return LiveActResult(status="cancelled", error_code="GENERATION_CANCELLED")
                if self.settings.liveact_mock:
                    return await self._mock_generate(job, cancel_flag, started)
                return await self._real_generate(job, cancel_flag, started)
        finally:
            self._cancel_flags.pop(job.generation_id, None)

    # ---- mock 实现 ----

    async def _mock_generate(
        self, job: LiveActJob, cancel_flag: asyncio.Event, started: float
    ) -> LiveActResult:
        """用参考图生成带嘴型节律的占位无声视频（明确标注 mock，格式与真实输出一致）。"""
        out = job.out_dir / f"{job.generation_id}_no_audio.mp4"
        out_dir_audio = job.tts_wav
        duration = _wav_seconds(out_dir_audio)
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            "24",
            "-t",
            str(duration),
            "-i",
            str(job.reference_image),
            "-f",
            "lavfi",
            "-t",
            str(duration),
            "-i",
            f"aevalsrc=0:s=48000:d={duration}",
            "-filter_complex",
            # d=1 + 输入侧 -framerate 24 -t duration：帧数=音频时长×24（±1 帧），
            # 与真实出片「帧数对齐音频」同规格；d=int(duration*fps) 的写法在
            # 24fps 输出下会让视频/音频时长差顶到 100ms 校验线（实测 101ms 丢段）
            "[0:v]scale=416:720,zoompan=z='1+0.02*sin(2*PI*on/24)':d=1:"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=416x720:fps=24,format=yuv420p[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-an",
            "-t",
            str(duration),
            str(out),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=job.timeout_s)
        except TimeoutError:
            proc.kill()
            return LiveActResult(status="timeout", error_code="GENERATION_TIMEOUT")
        if cancel_flag.is_set():
            out.unlink(missing_ok=True)
            return LiveActResult(status="cancelled", error_code="GENERATION_CANCELLED")
        if proc.returncode != 0:
            return LiveActResult(
                status="failed", error_code="MOCK_ENCODE_FAILED", metrics={"stderr": stderr.decode()[-300:]}
            )
        elapsed = time.perf_counter() - started
        return LiveActResult(
            status="success",
            video_no_audio=out,
            metrics={
                "liveact_ms": elapsed * 1000,
                "media_duration_s": duration,
                "rtf": elapsed / max(duration, 0.01),
                "mode": "mock",
            },
        )

    # ---- 真实实现（常驻 HTTP 服务，阶段 5.4）----

    async def _real_generate(
        self, job: LiveActJob, cancel_flag: asyncio.Event, started: float
    ) -> LiveActResult:
        """POST 常驻服务 /generate；取消经 /cancel 下发（服务端块边界生效）。"""
        import httpx

        settings = self.settings
        if settings.liveact_precision == "fp4" and not settings.liveact_fp4_experimental:
            raise AppError(
                ErrorCode.VALIDATION, "FP4 未开启（Feature Flag 默认关闭，AGENTS §6）", http_status=409
            )
        job.out_dir.mkdir(parents=True, exist_ok=True)
        url = f"{settings.liveact_server_url}/generate"
        payload = {
            "job_id": job.generation_id,
            "image": str(job.reference_image),
            "audio": str(job.tts_wav),
            "prompt": job.prompt,
            "out_dir": str(job.out_dir),
            "timeout_s": job.timeout_s,
        }
        try:
            async with httpx.AsyncClient(timeout=job.timeout_s + 60) as client:
                resp = await client.post(url, json=payload)
        except httpx.HTTPError as exc:
            return LiveActResult(
                status="failed",
                error_code="LIVEACT_UNREACHABLE",
                metrics={"error": str(exc)[-300:]},
            )
        if cancel_flag.is_set():
            return LiveActResult(status="cancelled", error_code="GENERATION_CANCELLED")
        if resp.status_code == 409:
            return LiveActResult(status="failed", error_code="GPU_BUSY", metrics={"error": resp.text[-300:]})
        if resp.status_code != 200:
            return LiveActResult(
                status="failed",
                error_code="LIVEACT_FAILED",
                metrics={"error": f"http {resp.status_code}: {resp.text[-300:]}"},
            )
        body = resp.json()
        elapsed = time.perf_counter() - started
        status = body.get("status", "failed")
        video = Path(body["video_path"]) if body.get("video_path") else None
        metrics = dict(body.get("metrics") or {})
        metrics["liveact_ms"] = metrics.get("liveact_ms", elapsed * 1000)
        if status == "success" and (video is None or not video.exists()):
            status, video = "failed", None
            metrics["error"] = "server reported success but video file missing"
        error_code = {
            "success": None,
            "cancelled": "GENERATION_CANCELLED",
            "timeout": "GENERATION_TIMEOUT",
        }.get(status, "LIVEACT_FAILED")
        return LiveActResult(status=status, video_no_audio=video, error_code=error_code, metrics=metrics)

    def _write_heartbeat(self) -> None:
        heartbeat = Path("data/cache/liveact_heartbeat.json")
        heartbeat.parent.mkdir(parents=True, exist_ok=True)
        heartbeat.write_text(
            json.dumps(
                {
                    "warmed_up": self._warmed_up,
                    "precision": self.settings.liveact_precision,
                    "mock": self.settings.liveact_mock,
                    "ts": time.time(),
                }
            )
        )


def _wav_seconds(path: Path) -> float:
    import wave

    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def create_worker(settings: Settings) -> LiveActWorker:
    return LiveActWorker(settings)
