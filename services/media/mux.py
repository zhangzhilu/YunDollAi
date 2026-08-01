"""FFmpeg 合成模板（§9.3）：无声视频 + 原 TTS WAV → H.264/AAC MP4。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


class MuxError(Exception):
    pass


async def _probe_duration(path: Path) -> float:
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise MuxError(f"ffprobe 时长失败: {stderr.decode()[-200:]}")
    return float(json.loads(stdout.decode())["format"]["duration"])


async def mux_response(video_no_audio: Path, tts_wav: Path, out_path: Path) -> Path:
    """按 §9.3 模板合成：c:v copy，AAC 192k，48kHz，PTS 从 0 开始，faststart。

    定长以音频为基准（-t wav 时长），不用 -shortest：-shortest + c:v copy 的
    音频截断受交织/AAC 帧量化影响不可控（实测音频被切短 ~90ms，顶破 100ms
    校验线丢段）。视频由同一份音频驱动生成、帧数向上取整覆盖音频，此处仅
    裁视频尾部 ≤1 帧（41ms），语音完整不丢字；音画差最坏 ≈62ms 留足校验余量。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wav_dur = await _probe_duration(tts_wav)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_no_audio),
        "-i",
        str(tts_wav),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-af",
        "aresample=48000:async=1:first_pts=0",
        "-t",
        f"{wav_dur:.3f}",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise MuxError(f"FFmpeg 合成失败: {stderr.decode()[-400:]}")
    return out_path
