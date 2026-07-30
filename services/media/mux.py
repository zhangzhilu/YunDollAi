"""FFmpeg 合成模板（§9.3）：无声视频 + 原 TTS WAV → H.264/AAC MP4。"""

from __future__ import annotations

import asyncio
from pathlib import Path


class MuxError(Exception):
    pass


async def mux_response(video_no_audio: Path, tts_wav: Path, out_path: Path) -> Path:
    """按 §9.3 模板合成：c:v copy，AAC 192k，48kHz，PTS 从 0 开始，faststart。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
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
        "-shortest",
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
