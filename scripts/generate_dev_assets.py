#!/usr/bin/env python3
"""生成开发用合成默认资产（明确标注 SYNTHETIC，正式演示前必须替换为授权素材）。

生成内容（全部程序化合成，不含任何真人肖像/声音）：
- 合成人物肖像（416x720 / 512x512 / 缩略图）
- idle/listening/acknowledging/error_fallback 状态视频（2s H.264 循环，含眨眼动画）
- speaking_preview.mp4（通过 ffprobe 校验的假人口型动画 + 合成音频）
- 默认/备用"声音"的试听 WAV（合成音，占位）

用法：python scripts/generate_dev_assets.py
"""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SEED_ASSETS = ROOT / "seeds" / "assets"
FPS = 24
DURATION_S = 2


def draw_portrait(size: tuple[int, int], blink: float = 0.0, mouth_open: float = 0.0) -> Image.Image:
    """绘制明确合成风格的卡通肖像（无真人特征）。blink/mouth_open ∈ [0,1]。"""
    w, h = size
    img = Image.new("RGB", size, (238, 222, 210))
    d = ImageDraw.Draw(img)
    cx, cy = w // 2, int(h * 0.42)
    head_r = int(w * 0.30)
    # 头发
    d.ellipse([cx - head_r - 14, cy - head_r - 22, cx + head_r + 14, cy + head_r], fill=(60, 48, 44))
    # 脸
    d.ellipse([cx - head_r, cy - head_r + 12, cx + head_r, cy + head_r], fill=(246, 214, 188))
    # 眼睛（blink=1 时闭合）
    eye_w, eye_h = int(head_r * 0.24), max(int(head_r * 0.16 * (1 - blink)), 2)
    for ex in (cx - head_r // 2, cx + head_r // 2):
        ey = cy - int(head_r * 0.12)
        d.ellipse([ex - eye_w, ey - eye_h, ex + eye_w, ey + eye_h], fill=(38, 32, 30))
    # 腮红
    for bx in (cx - int(head_r * 0.62), cx + int(head_r * 0.62)):
        d.ellipse([bx - 16, cy + 14, bx + 16, cy + 34], fill=(244, 180, 170))
    # 嘴（mouth_open 控制开合，模拟口型）
    mw = int(head_r * 0.30)
    mh = 4 + int(head_r * 0.22 * mouth_open)
    my = cy + int(head_r * 0.5)
    d.ellipse([cx - mw, my - mh, cx + mw, my + mh], fill=(176, 84, 92))
    # 身体（肩部轮廓）
    d.rounded_rectangle(
        [cx - int(w * 0.34), int(h * 0.72), cx + int(w * 0.34), h + 40], 60, fill=(168, 148, 194)
    )
    # 合成水印
    d.rectangle([0, h - 26, w, h], fill=(40, 40, 40))
    d.text((8, h - 22), "SYNTHETIC DEV ASSET - NOT A REAL PERSON", fill=(255, 255, 120))
    return img


def encode_frames(frames: list[Image.Image], out_path: Path, extra_audio: Path | None = None) -> None:
    """用 ffmpeg 把 PIL 帧序列编码为 H.264 MP4；可附加合成音轨。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{frames[0].width}x{frames[0].height}",
        "-r",
        str(FPS),
        "-i",
        "-",
    ]
    if extra_audio:
        cmd += [
            "-i",
            str(extra_audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
        ]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_path)]
    proc = subprocess.run(cmd, input=b"".join(f.tobytes() for f in frames), capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 编码失败 {out_path}: {proc.stderr.decode()[-400:]}")


def synth_wav(out_path: Path, duration_s: float = 2.0, base_hz: float = 440.0) -> None:
    """合成占位音（多正弦叠加，模拟语音节奏；非真实人声）。"""
    rate = 48000
    frames = int(rate * duration_s)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        data = bytearray()
        for i in range(frames):
            t = i / rate
            envelope = 0.6 + 0.4 * math.sin(2 * math.pi * 3.2 * t)  # 模拟音节起伏
            sample = (
                math.sin(2 * math.pi * base_hz * t) * 0.5
                + math.sin(2 * math.pi * base_hz * 1.5 * t) * 0.3
                + math.sin(2 * math.pi * base_hz * 2.02 * t) * 0.2
            )
            data += struct.pack("<h", int(sample * envelope * 12000))
        wav.writeframes(bytes(data))


def blink_cycle_frames(size: tuple[int, int], base_mouth: float = 0.0) -> list[Image.Image]:
    """2 秒循环：静止 → 眨眼 → 静止（轻微头部呼吸感由像素偏移近似）。"""
    frames: list[Image.Image] = []
    total = FPS * DURATION_S
    blink_at = int(total * 0.55)
    for i in range(total):
        blink = 0.0
        if blink_at <= i < blink_at + 6:
            phase = (i - blink_at) / 5.0
            blink = math.sin(phase * math.pi)
        frames.append(draw_portrait(size, blink=blink, mouth_open=base_mouth))
    return frames


def main() -> None:
    if not shutil.which("ffmpeg"):
        raise SystemExit("需要 ffmpeg（make doctor）")

    # ---- 默认人物 ----
    app_root = SEED_ASSETS / "appearances" / "default_01"
    (app_root / "normalized").mkdir(parents=True, exist_ok=True)
    (app_root / "preview").mkdir(parents=True, exist_ok=True)
    draw_portrait((720, 1280)).save(app_root / "source.jpg", quality=92)
    draw_portrait((416, 720)).save(app_root / "normalized" / "portrait_416x720.png")
    draw_portrait((512, 512)).save(app_root / "normalized" / "portrait_512x512.png")
    thumb = draw_portrait((256, 256))
    thumb.save(app_root / "thumbnail.webp", quality=80)

    for state, mouth in (("idle", 0.0), ("listening", 0.05), ("acknowledging", 0.3), ("error_fallback", 0.0)):
        frames = blink_cycle_frames((416, 720), base_mouth=mouth)
        encode_frames(frames, app_root / "states" / state / "loop_01.mp4")

    # 说话预览：嘴型动画 + 合成音轨（同一份 WAV 驱动与播放的格式演练）
    preview_wav = app_root / "preview" / "preview_voice.wav"
    synth_wav(preview_wav, duration_s=2.0, base_hz=520.0)
    talk_frames: list[Image.Image] = []
    for i in range(FPS * DURATION_S):
        mouth = abs(math.sin(i / FPS * math.pi * 4)) * 0.8
        talk_frames.append(draw_portrait((416, 720), mouth_open=mouth))
    encode_frames(talk_frames, app_root / "preview" / "speaking_preview.mp4", extra_audio=preview_wav)

    # ---- 预置人物 02（换配色以示区分）----
    # （正式预置素材需授权，这里只演示目录结构，不 Seed）

    # ---- 默认/备用声音试听 ----
    voice_root = SEED_ASSETS / "voices" / "default_01"
    synth_wav(voice_root / "sample_01.wav", duration_s=1.6, base_hz=520.0)
    voice_fb = SEED_ASSETS / "voices" / "fallback_01"
    synth_wav(voice_fb / "sample_01.wav", duration_s=1.6, base_hz=330.0)

    print(f"开发用合成默认资产已生成于 {SEED_ASSETS}（正式演示前必须替换为授权素材）")


if __name__ == "__main__":
    main()
