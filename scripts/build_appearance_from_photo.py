#!/usr/bin/env python3
"""从授权照片构建人物资产包（人脸感知裁切 + 状态循环视频 + manifest 就绪）。

用途：把单张真人照片处理成 LiveAct 资产目录结构：
  source.jpg / normalized/portrait_416x720.png / normalized/portrait_512x512.png /
  thumbnail.webp / states/{idle,listening,acknowledging,error_fallback}/loop_01.mp4 /
  preview/{preview_voice.wav,speaking_preview.mp4}

裁切策略：OpenCV Haar 检测最大人脸 → 9:16 竖幅（人脸占比 ~13%，位于上 1/3），
保证通过 image_pipeline 的 MIN_FACE_RATIO=0.08 校验。竖幅仅作 LiveAct 模型输入；
浏览器展示的状态循环视频用完整原图（等比缩放至 1280x720，不裁切场景），
遵循"用户上传什么比例的图就按原比例完整显示"。
状态循环：静态照片 Ken Burns 微缩放（±2%），各状态相位/幅度不同以示区分。

用法：python scripts/build_appearance_from_photo.py <照片> <输出包目录>
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from generate_dev_assets import FPS, DURATION_S, encode_frames, synth_wav  # noqa: E402
from services.image_pipeline.pipeline import OpenCVFaceDetector  # noqa: E402

PORTRAIT = (416, 720)  # 9:16 竖幅（LiveAct 模型输入）
SQUARE = (512, 512)
LANDSCAPE = (1280, 720)  # 浏览器展示的状态循环视频画幅（等比不裁切）
TARGET_FACE_RATIO = 0.13  # 人脸面积占竖幅画幅目标比例
ASPECT = PORTRAIT[0] / PORTRAIT[1]


def fit_cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """等比缩放至覆盖目标画幅后居中裁掉零头（不变形、不裁场景）。"""
    scale = max(size[0] / img.width, size[1] / img.height)
    scaled = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    x0 = (scaled.width - size[0]) // 2
    y0 = (scaled.height - size[1]) // 2
    return scaled.crop((x0, y0, x0 + size[0], y0 + size[1]))


def detect_face(img: Image.Image) -> tuple[int, int, int, int]:
    """正面 Haar 检测；失败时旋转图像重试（容忍平面内头部倾斜 ±40°）。"""
    import numpy as np

    detector = OpenCVFaceDetector()
    arr = np.array(img.convert("RGB"))
    faces = detector.detect(arr)
    if faces:
        return max(faces, key=lambda b: b[2] * b[3])

    # 旋转回退：在旋转后的图上检测，再映射回原图坐标
    for angle in (-20, 20, -30, 30, -40, 40):
        rot = img.rotate(angle, expand=True, resample=Image.BICUBIC)
        faces = detector.detect(np.array(rot.convert("RGB")))
        if not faces:
            continue
        # 旋转图的人脸框中心映射回原图
        box = max(faces, key=lambda b: b[2] * b[3])
        rcx, rcy = box[0] + box[2] / 2, box[1] + box[3] / 2
        # PIL rotate(expand) 的逆变换：先平移到旋转图中心，反向旋转，再平移回原图中心
        rad = math.radians(-angle)
        ox, oy = rot.width / 2, rot.height / 2
        dx, dy = rcx - ox, rcy - oy
        cx = img.width / 2 + dx * math.cos(rad) - dy * math.sin(rad)
        cy = img.height / 2 + dx * math.sin(rad) + dy * math.cos(rad)
        s = max(box[2], box[3])  # 旋转后框有误差，取边长上限按正方形近似
        return (int(cx - s / 2), int(cy - s / 2), int(s), int(s))
    raise SystemExit("未检测到人脸，无法自动裁切（换正面清晰照片）")


def portrait_crop(img: Image.Image, face: tuple[int, int, int, int]) -> Image.Image:
    """以人脸为锚点裁 9:16 竖幅：人脸面积≈13%、人脸中心位于画幅上 30% 处。"""
    fw, fh = face[2], face[3]
    crop_area = (fw * fh) / TARGET_FACE_RATIO
    ch = int(math.sqrt(crop_area / ASPECT))
    cw = int(ch * ASPECT)
    cw = min(cw, img.width)
    ch = min(ch, img.height)
    fcx = face[0] + fw // 2
    x0 = min(max(fcx - cw // 2, 0), img.width - cw)
    # 人脸中心放在画幅 30% 高度处（头顶留白 + 肩部入镜）
    y0 = min(max(face[1] + fh // 2 - int(ch * 0.30), 0), img.height - ch)
    return img.crop((x0, y0, x0 + cw, y0 + ch)).resize(PORTRAIT, Image.LANCZOS)


def square_crop(img: Image.Image, face: tuple[int, int, int, int]) -> Image.Image:
    side = min(int(face[2] * 2.6), img.width, img.height)
    fcx, fcy = face[0] + face[2] // 2, face[1] + face[3] // 2
    x0 = min(max(fcx - side // 2, 0), img.width - side)
    y0 = min(max(fcy - side // 2, 0), img.height - side)
    return img.crop((x0, y0, x0 + side, y0 + side)).resize(SQUARE, Image.LANCZOS)


def ken_burns_frames(base: Image.Image, amp: float, phase: float) -> list[Image.Image]:
    """2 秒微缩放循环（首尾帧一致可无缝 loop）。"""
    total = FPS * DURATION_S
    frames: list[Image.Image] = []
    for i in range(total):
        zoom = 1.0 + amp * math.sin(2 * math.pi * i / total + phase)
        zw, zh = int(base.width * zoom), int(base.height * zoom)
        scaled = base.resize((zw, zh), Image.BILINEAR)
        x0 = (zw - base.width) // 2
        y0 = (zh - base.height) // 2
        frames.append(scaled.crop((x0, y0, x0 + base.width, y0 + base.height)))
    return frames


def build(photo: Path, out: Path) -> None:
    img = Image.open(photo).convert("RGB")
    face = detect_face(img)
    print(f"人脸框 {face}，原图 {img.width}x{img.height}")

    (out / "normalized").mkdir(parents=True, exist_ok=True)
    (out / "preview").mkdir(parents=True, exist_ok=True)
    img.save(out / "source.jpg", quality=92)

    portrait = portrait_crop(img, face)
    portrait.save(out / "normalized" / "portrait_416x720.png")
    square = square_crop(img, face)
    square.save(out / "normalized" / "portrait_512x512.png")
    square.resize((256, 256), Image.LANCZOS).save(out / "thumbnail.webp", quality=82)

    # 展示用底图：完整原图等比缩放（用户上传什么比例就按原比例显示）
    landscape = fit_cover(img, LANDSCAPE)

    # 状态循环：idle 平静 / listening 专注(相位提前) / acknowledging 点头感(幅度大) / error 复用 idle
    for state, amp, phase in (
        ("idle", 0.012, 0.0),
        ("listening", 0.012, math.pi / 2),
        ("acknowledging", 0.022, 0.0),
    ):
        encode_frames(ken_burns_frames(landscape, amp, phase), out / "states" / state / "loop_01.mp4")
    encode_frames(ken_burns_frames(landscape, 0.012, 0.0), out / "states" / "error_fallback" / "loop_01.mp4")

    # 说话预览：微缩放画面 + 合成音轨（同 WAV 驱动播放的格式演练）
    preview_wav = out / "preview" / "preview_voice.wav"
    synth_wav(preview_wav, duration_s=2.0, base_hz=520.0)
    encode_frames(
        ken_burns_frames(landscape, 0.02, 0.0),
        out / "preview" / "speaking_preview.mp4",
        extra_audio=preview_wav,
    )
    print(f"资产包已生成: {out}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    build(Path(sys.argv[1]), Path(sys.argv[2]))
