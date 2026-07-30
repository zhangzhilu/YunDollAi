"""音画同步测试（§9、AGENTS.md 必须测试 15）：FFmpeg 合成 + ffprobe 校验。"""

from __future__ import annotations

import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from services.media.mux import mux_response
from services.media.validate import MAX_DURATION_DIFF_MS, MediaValidationError, validate_media

pytestmark = pytest.mark.asyncio


def make_tone_wav(path: Path, seconds: float, rate: int = 48000) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * seconds)):
            t = i / rate
            sample = math.sin(2 * math.pi * 440 * t) * 0.6
            frames += struct.pack("<h", int(sample * 12000))
        wav.writeframes(bytes(frames))


def make_silent_video(path: Path, seconds: float, fps: int = 24) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x336699:s=416x720:r={fps}:d={seconds}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


async def test_mux_and_validate_sync(tmp_path: Path) -> None:
    """同一 WAV + 无声视频合成后：PTS 从 0、音画差 ≤100ms、H.264/AAC。"""
    wav = tmp_path / "tts.wav"
    video = tmp_path / "no_audio.mp4"
    out = tmp_path / "response.mp4"
    make_tone_wav(wav, 2.0)
    make_silent_video(video, 2.0)

    await mux_response(video, wav, out)
    report = await validate_media(out, expected_fps=24.0)

    assert report.ok
    assert report.duration_diff_ms <= MAX_DURATION_DIFF_MS
    assert report.video_codec == "h264"
    assert report.audio_codec == "aac"
    assert abs(report.video_fps - 24.0) < 0.5
    assert report.frame_count >= 2.0 * 24 * 0.9


async def test_validate_rejects_broken_file(tmp_path: Path) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a real mp4")
    with pytest.raises(MediaValidationError):
        await validate_media(broken)


async def test_validate_rejects_missing_audio(tmp_path: Path) -> None:
    video = tmp_path / "silent.mp4"
    make_silent_video(video, 1.0)
    with pytest.raises(MediaValidationError) as exc_info:
        await validate_media(video)
    assert any("音频流不存在" in e for e in exc_info.value.report.errors)


async def test_validate_rejects_large_av_drift(tmp_path: Path) -> None:
    """音画时长差 >100ms 必须被拒绝。"""
    wav = tmp_path / "long.wav"
    video = tmp_path / "short.mp4"
    out = tmp_path / "drift.mp4"
    make_tone_wav(wav, 3.0)
    make_silent_video(video, 1.0)
    # 不用 -shortest 直接合成，制造漂移
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video),
        "-i",
        str(wav),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        str(out),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    with pytest.raises(MediaValidationError) as exc_info:
        await validate_media(out)
    assert any("时长差" in e for e in exc_info.value.report.errors)
