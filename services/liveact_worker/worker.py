"""LiveAct Worker：单任务 GPU 推理封装（§8.2、§8.3）。

真实模式通过子进程调用官方 generate.py（锁定 Commit），输入 JSON 任务文件；
mock 模式生成与目标规格一致的占位无声视频（dev/test 专用，禁止冒充真实生成）。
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
        # 真实模式：启动常驻子进程并执行固定测试音频预热（阶段5 接官方基准后完成）
        raise NotImplementedError(
            "真实 LiveAct Worker 需先通过阶段5 官方 FP8 基准（见 docs/benchmarking.md）"
        )

    def request_cancel(self, generation_id: str) -> None:
        flag = self._cancel_flags.get(generation_id)
        if flag:
            flag.set()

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
            "-i",
            str(job.reference_image),
            "-f",
            "lavfi",
            "-t",
            str(duration),
            "-i",
            f"aevalsrc=0:s=48000:d={duration}",
            "-filter_complex",
            f"[0:v]scale=416:720,zoompan=z='1+0.02*sin(2*PI*on/24)':d={int(duration * self.settings.liveact_fps)}:"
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

    # ---- 真实实现（阶段5 基准后启用）----

    async def _real_generate(
        self, job: LiveActJob, cancel_flag: asyncio.Event, started: float
    ) -> LiveActResult:
        """调用官方 generate.py（子进程）；每个视频块边界检查取消标志。"""
        settings = self.settings
        job.out_dir.mkdir(parents=True, exist_ok=True)
        input_json = job.out_dir / f"{job.generation_id}_input.json"
        input_json.write_text(
            json.dumps(
                {
                    "image": str(job.reference_image),
                    "audio": str(job.tts_wav),
                    "prompt": job.prompt,
                    "out_dir": str(job.out_dir),
                },
                ensure_ascii=False,
            )
        )
        cmd = [
            "python",
            "generate.py",
            "--size",
            settings.liveact_size,
            "--ckpt_dir",
            settings.liveact_model_path,
            "--wav2vec_dir",
            settings.liveact_wav2vec_path,
            "--fps",
            str(settings.liveact_fps),
            "--input_json",
            str(input_json),
            "--dura_print",
        ]
        if settings.liveact_precision == "fp8":
            cmd.append("--fp8_kv_cache")
        elif settings.liveact_precision == "fp4":
            if not settings.liveact_fp4_experimental:
                raise AppError(
                    ErrorCode.VALIDATION, "FP4 未通过阶段5 基准，Feature Flag 关闭", http_status=409
                )
            cmd.append("--fp4_gemm")
        if settings.liveact_block_offload:
            cmd.append("--block_offload")
        if settings.liveact_t5_cpu:
            cmd.append("--t5_cpu")

        env = {"USE_CHANNELS_LAST_3D": "1", "CUDA_VISIBLE_DEVICES": "0", "PATH": "/usr/bin:/bin"}
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=settings.liveact_repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        # 块边界取消：轮询取消标志，安全终止子进程
        while proc.returncode is None:
            if cancel_flag.is_set():
                proc.terminate()
                await asyncio.sleep(2)
                if proc.returncode is None:
                    proc.kill()
                return LiveActResult(status="cancelled", error_code="GENERATION_CANCELLED")
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=1.0)
            except TimeoutError:
                elapsed = time.perf_counter() - started
                if elapsed > job.timeout_s:
                    proc.kill()
                    return LiveActResult(status="timeout", error_code="GENERATION_TIMEOUT")
        if proc.returncode != 0:
            stderr = await proc.stderr.read() if proc.stderr else b""
            return LiveActResult(
                status="failed", error_code="LIVEACT_FAILED", metrics={"stderr": stderr.decode()[-400:]}
            )
        video = next(job.out_dir.glob("*.mp4"), None)
        elapsed = time.perf_counter() - started
        return LiveActResult(
            status="success" if video else "failed",
            video_no_audio=video,
            error_code=None if video else "LIVEACT_NO_OUTPUT",
            metrics={"liveact_ms": elapsed * 1000, "mode": "real"},
        )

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
