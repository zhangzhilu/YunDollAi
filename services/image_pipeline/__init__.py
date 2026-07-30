"""图片流水线：上传安全、检测、标准化、自定义人物 Provisioning（§5.4、§5.5）。

流水线：扩展名+真实 MIME → 去 EXIF/GPS → 重解码重编码 → 单人脸/关键点/清晰度/
亮度/遮挡/姿态/面积检测 → 裁切缩放 → 416×720、512×512、缩略图。
"""

from services.image_pipeline.pipeline import ImagePipeline, PipelineResult

__all__ = ["ImagePipeline", "PipelineResult"]
