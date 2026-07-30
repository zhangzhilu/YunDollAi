"""照片服务端处理流水线（§5.5）。结构化错误码见 packages/contracts/errors。"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from packages.contracts.errors import AppError, ErrorCode
from packages.logging.logging import get_logger

logger = get_logger(__name__)

ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024  # 20MB
MIN_RESOLUTION = 512  # 建议 ≥1024，最低 512
MIN_FACE_RATIO = 0.08  # 人脸面积占图比例下限
MAX_YAW_DEG = 20.0
MIN_BRIGHTNESS = 40.0
MIN_BLUR_VAR = 60.0  # Laplacian 方差下限


@dataclass
class DetectionReport:
    face_count: int = 0
    face_box: tuple[int, int, int, int] | None = None
    face_ratio: float = 0.0
    yaw_deg: float = 0.0
    brightness: float = 0.0
    blur_var: float = 0.0
    occluded: bool = False
    details: dict = field(default_factory=dict)


@dataclass
class PipelineResult:
    asset_dir: Path
    normalized_416x720: Path
    normalized_512x512: Path
    thumbnail: Path
    detection: DetectionReport


def _sniff_mime(data: bytes) -> str | None:
    """真实 MIME 嗅探（不看扩展名）。"""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class ImagePipeline:
    """同步 CPU 流水线（在线程池中调用，勿阻塞事件循环）。"""

    def __init__(self, face_detector=None) -> None:
        # face_detector 可注入（测试替身）；默认 OpenCV Haar
        self._detector = face_detector or OpenCVFaceDetector()

    def process(self, data: bytes, filename: str, asset_dir: Path, rights_confirmed: bool) -> PipelineResult:
        if not rights_confirmed:
            raise AppError(ErrorCode.RIGHTS_NOT_CONFIRMED)
        if len(data) > MAX_IMAGE_BYTES:
            raise AppError(ErrorCode.FILE_TOO_LARGE)
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise AppError(ErrorCode.UNSUPPORTED_FORMAT)
        mime = _sniff_mime(data)
        if mime not in ALLOWED_MIME:
            raise AppError(ErrorCode.UNSUPPORTED_FORMAT)

        # 重解码重编码：隔离恶意内容；Image 加载即剥离 EXIF/GPS（不复制 exif 到输出）
        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception as exc:
            raise AppError(ErrorCode.UNSUPPORTED_FORMAT, detail={"reason": str(exc)}) from exc
        if min(image.size) < MIN_RESOLUTION:
            raise AppError(ErrorCode.FACE_TOO_SMALL, f"分辨率过低（最低 {MIN_RESOLUTION}px）")

        detection = self.detect(image)
        self._assert_quality(detection)

        asset_dir.mkdir(parents=True, exist_ok=True)
        (asset_dir / "original").mkdir(exist_ok=True)
        (asset_dir / "normalized").mkdir(exist_ok=True)
        (asset_dir / "preview").mkdir(exist_ok=True)

        # 原图重编码保存（剥离元数据）
        source_path = asset_dir / "original" / "source.jpg"
        image.save(source_path, "JPEG", quality=92)

        p416 = asset_dir / "normalized" / "portrait_416x720.png"
        p512 = asset_dir / "normalized" / "portrait_512x512.png"
        thumb = asset_dir / "preview" / "thumbnail.webp"
        self._crop_normalize(image, detection, (416, 720)).save(p416, "PNG")
        self._crop_normalize(image, detection, (512, 512)).save(p512, "PNG")
        self._crop_normalize(image, detection, (256, 256)).save(thumb, "WEBP", quality=80)

        return PipelineResult(
            asset_dir=asset_dir,
            normalized_416x720=p416,
            normalized_512x512=p512,
            thumbnail=thumb,
            detection=detection,
        )

    # ---- 检测 ----

    def detect(self, image: Image.Image) -> DetectionReport:
        arr = np.asarray(image)
        gray = np.asarray(image.convert("L"))

        report = DetectionReport()
        report.brightness = float(gray.mean())
        report.blur_var = self._laplacian_var(gray)
        faces = self._detector.detect(arr)
        report.face_count = len(faces)
        if faces:
            # 最大人脸
            box = max(faces, key=lambda b: b[2] * b[3])
            report.face_box = box
            report.face_ratio = (box[2] * box[3]) / (arr.shape[0] * arr.shape[1])
            report.yaw_deg = self._estimate_yaw(gray, box)
            report.occluded = self._estimate_occlusion(gray, box)
        report.details = {"size": image.size}
        return report

    def _assert_quality(self, d: DetectionReport) -> None:
        if d.face_count == 0:
            raise AppError(ErrorCode.NO_FACE)
        if d.face_count > 1:
            raise AppError(ErrorCode.MULTIPLE_FACES)
        if d.face_ratio < MIN_FACE_RATIO:
            raise AppError(ErrorCode.FACE_TOO_SMALL)
        if abs(d.yaw_deg) > MAX_YAW_DEG:
            raise AppError(ErrorCode.POSE_TOO_LARGE, detail={"yaw_deg": d.yaw_deg})
        if d.brightness < MIN_BRIGHTNESS:
            raise AppError(ErrorCode.IMAGE_TOO_DARK, detail={"brightness": d.brightness})
        if d.blur_var < MIN_BLUR_VAR:
            raise AppError(ErrorCode.IMAGE_TOO_BLURRY, detail={"blur_var": d.blur_var})
        if d.occluded:
            raise AppError(ErrorCode.FACE_OCCLUDED)

    @staticmethod
    def _laplacian_var(gray: np.ndarray) -> float:
        """无 OpenCV 依赖的 Laplacian 方差（4 邻域）。"""
        g = gray.astype(np.float32)
        lap = -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
        return float(lap.var())

    @staticmethod
    def _estimate_yaw(gray: np.ndarray, box: tuple[int, int, int, int]) -> float:
        """轻量偏航估计：人脸区域左右半亮度/边缘差近似（精确姿态由 mediapipe 可选实现）。"""
        x, y, w, h = box
        face = gray[y : y + h, x : x + w]
        if face.size == 0:
            return 0.0
        left = face[:, : w // 2].mean()
        right = face[:, w // 2 :].mean()
        asym = abs(left - right) / max(face.mean(), 1.0)
        return float(min(asym * 60.0, 45.0))

    @staticmethod
    def _estimate_occlusion(gray: np.ndarray, box: tuple[int, int, int, int]) -> bool:
        """眼睛区域异常暗（墨镜/遮挡）或嘴部区域方差异常低的启发式判断。"""
        x, y, w, h = box
        face = gray[y : y + h, x : x + w]
        if face.size == 0:
            return True
        eye_band = face[int(h * 0.2) : int(h * 0.45), :]
        mouth_band = face[int(h * 0.65) : int(h * 0.9), :]
        if eye_band.size and eye_band.mean() < 25:
            return True
        return bool(mouth_band.size and mouth_band.std() < 2.0)

    @staticmethod
    def _crop_normalize(
        image: Image.Image, detection: DetectionReport, out_size: tuple[int, int]
    ) -> Image.Image:
        """以人脸为中心裁切到目标宽高比（胸部以上构图），再缩放。"""
        w, h = image.size
        target_ratio = out_size[0] / out_size[1]
        if detection.face_box:
            x, y, fw, fh = detection.face_box
            cx, cy = x + fw // 2, y + fh // 2
            crop_h = int(fh * 3.2)  # 胸部以上：头高约 1/3
            crop_w = int(crop_h * target_ratio)
            if crop_w > w:
                crop_w = w
                crop_h = int(crop_w / target_ratio)
            if crop_h > h:
                crop_h = h
                crop_w = int(crop_h * target_ratio)
            left = min(max(cx - crop_w // 2, 0), w - crop_w)
            top = min(max(cy - int(crop_h * 0.38), 0), h - crop_h)
            image = image.crop((left, top, left + crop_w, top + crop_h))
        return image.resize(out_size, Image.LANCZOS)


class OpenCVFaceDetector:
    """OpenCV Haar 级联人脸检测（正面）。

    模型文件 vendored 于 third_party/models/opencv/（OpenCV 4.10.0，Apache-2.0，
    见 third_party/LOCKS.md）；也可通过 YUNDOLL_HAAR_CASCADE 环境变量覆盖。
    """

    def __init__(self) -> None:
        import os

        import cv2

        default_path = (
            Path(__file__).resolve().parents[2]
            / "third_party"
            / "models"
            / "opencv"
            / "haarcascade_frontalface_default.xml"
        )
        cascade_path = os.environ.get("YUNDOLL_HAAR_CASCADE", str(default_path))
        self._cascade = cv2.CascadeClassifier(cascade_path)
        if self._cascade.empty():
            raise RuntimeError(f"OpenCV Haar 级联模型加载失败: {cascade_path}")

    def detect(self, bgr_or_rgb: np.ndarray) -> list[tuple[int, int, int, int]]:
        import cv2

        gray = cv2.cvtColor(bgr_or_rgb, cv2.COLOR_RGB2GRAY)
        faces = self._cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
        return [(int(x), int(y), int(w), int(h)) for (x, y, w, h) in faces]
