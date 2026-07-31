#!/usr/bin/env python3
"""从授权照片构建人物资产包（人脸感知裁切 + 状态循环视频 + manifest 就绪）。

用途：把单张真人照片处理成 LiveAct 资产目录结构：
  source.jpg / normalized/portrait_416x720.png / normalized/portrait_512x512.png /
  thumbnail.webp / states/{idle,listening,acknowledging,error_fallback}/loop_01.mp4 /
  preview/{preview_voice.wav,speaking_preview.mp4}

裁切策略：OpenCV Haar 检测最大人脸 → 9:16 竖幅（人脸占比 ~13%，位于上 1/3），
保证通过 image_pipeline 的 MIN_FACE_RATIO=0.08 校验。竖幅既是 LiveAct 模型输入，
也是浏览器展示画面（视觉定稿 2026-07-31：裁剪画面居中固定、不闪不动，
四周羽化融入纯黑背景；16:9 整幅循环方案已废弃）。
状态循环：静态竖幅（无 Ken Burns 运动），四个状态共用同一段视频——
前端不按状态换源，彻底消除换源闪切。

用法：python scripts/build_appearance_from_photo.py <照片> <输出包目录>
"""

from __future__ import annotations

import math
import shutil
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from generate_dev_assets import FPS, DURATION_S, encode_frames, synth_wav  # noqa: E402
from services.image_pipeline.pipeline import OpenCVFaceDetector  # noqa: E402

PORTRAIT = (416, 720)  # 9:16 竖幅（LiveAct 模型输入 & 浏览器展示画幅）
SQUARE = (512, 512)
TARGET_FACE_RATIO = 0.13  # 人脸面积占竖幅画幅目标比例
ASPECT = PORTRAIT[0] / PORTRAIT[1]
STILL_FRAMES = FPS * DURATION_S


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

    # 状态循环：静态竖幅，四状态同一段（画面固定不动，换源即闪切，故不换源）
    idle = out / "states" / "idle" / "loop_01.mp4"
    encode_frames([portrait] * STILL_FRAMES, idle)
    for state in ("listening", "acknowledging", "error_fallback"):
        target = out / "states" / state / "loop_01.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(idle, target)

    # 说话预览：静态竖幅画面 + 合成音轨（同 WAV 驱动播放的格式演练）
    preview_wav = out / "preview" / "preview_voice.wav"
    synth_wav(preview_wav, duration_s=2.0, base_hz=520.0)
    encode_frames(
        [portrait] * STILL_FRAMES,
        out / "preview" / "speaking_preview.mp4",
        extra_audio=preview_wav,
    )
    print(f"资产包已生成: {out}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    build(Path(sys.argv[1]), Path(sys.argv[2]))
