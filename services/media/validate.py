"""ffprobe 自动校验（§9.4）。

失败条件：流缺失/容器损坏；首 PTS 明显非 0；音画时长差 >100ms；
帧率与配置不一致；帧数明显不足；文件为空或异常巨大。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

MAX_DURATION_DIFF_MS = 100
MAX_FILE_BYTES = 512 * 1024 * 1024  # 512MB 异常上限


class MediaValidationError(Exception):
    def __init__(self, report: MediaValidationReport) -> None:
        self.report = report
        super().__init__(f"媒体校验失败: {report.errors}")


@dataclass
class MediaValidationReport:
    path: str
    ok: bool = False
    duration_video_ms: float = 0.0
    duration_audio_ms: float = 0.0
    duration_diff_ms: float = 0.0
    video_fps: float = 0.0
    frame_count: int = 0
    video_codec: str = ""
    audio_codec: str = ""
    errors: list[str] = field(default_factory=list)


async def _probe(path: Path) -> dict:
    proc = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise MediaValidationError(
            MediaValidationReport(path=str(path), errors=[f"ffprobe 失败: {stderr.decode()[-200:]}"])
        )
    return json.loads(stdout.decode())


def _stream_fps(stream: dict) -> float:
    rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
    num, _, den = rate.partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


async def validate_media(path: Path, expected_fps: float = 24.0) -> MediaValidationReport:
    """校验单个 MP4；失败抛 MediaValidationError（携带完整报告）。"""
    report = MediaValidationReport(path=str(path))

    if not path.is_file():
        report.errors.append("文件不存在")
        raise MediaValidationError(report)
    size = path.stat().st_size
    if size == 0:
        report.errors.append("文件为空")
        raise MediaValidationError(report)
    if size > MAX_FILE_BYTES:
        report.errors.append(f"文件异常巨大: {size} bytes")

    data = await _probe(path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if video is None:
        report.errors.append("视频流不存在")
    if audio is None:
        report.errors.append("音频流不存在")
    if report.errors:
        raise MediaValidationError(report)

    assert video is not None and audio is not None
    report.video_codec = video.get("codec_name", "")
    report.audio_codec = audio.get("codec_name", "")
    if report.video_codec != "h264":
        report.errors.append(f"视频编码非 H.264: {report.video_codec}")
    if report.audio_codec != "aac":
        report.errors.append(f"音频编码非 AAC: {report.audio_codec}")

    # 首 PTS
    for label, stream in (("video", video), ("audio", audio)):
        start_pts = float(stream.get("start_pts") or 0)
        start_time = float(stream.get("start_time") or 0)
        if abs(start_time) > 0.05:
            report.errors.append(f"{label} 首 PTS 非 0: pts={start_pts} time={start_time}")

    # 时长差
    v_dur = float(video.get("duration") or data.get("format", {}).get("duration") or 0)
    a_dur = float(audio.get("duration") or 0)
    report.duration_video_ms = v_dur * 1000
    report.duration_audio_ms = a_dur * 1000
    report.duration_diff_ms = abs(v_dur - a_dur) * 1000
    if report.duration_diff_ms > MAX_DURATION_DIFF_MS:
        report.errors.append(f"音画时长差 {report.duration_diff_ms:.0f}ms > {MAX_DURATION_DIFF_MS}ms")

    # 帧率与帧数
    report.video_fps = _stream_fps(video)
    if abs(report.video_fps - expected_fps) > 0.5:
        report.errors.append(f"帧率 {report.video_fps:.2f} 与配置 {expected_fps} 不一致")
    report.frame_count = int(video.get("nb_frames") or 0)
    expected_frames = v_dur * expected_fps
    if report.frame_count < expected_frames * 0.9:
        report.errors.append(f"帧数 {report.frame_count} 明显低于时长×目标帧率 ({expected_frames:.0f})")

    report.ok = not report.errors
    if not report.ok:
        raise MediaValidationError(report)
    return report
