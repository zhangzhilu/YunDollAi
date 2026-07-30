"""媒体服务：FFmpeg 合成、ffprobe 校验、预览缓存、媒体存储（§9）。

不可违反的同步规则：
- 同一份 TTS WAV 同时作为 LiveAct 驱动音频和最终播放音频；
- 音视频 PTS 均从 0 开始；时长差 ≤100ms；
- ffprobe 校验失败的媒体不得进入 ready 状态。
"""

from services.media.mux import MuxError, mux_response
from services.media.validate import MediaValidationError, MediaValidationReport, validate_media

__all__ = ["MediaValidationError", "MediaValidationReport", "MuxError", "mux_response", "validate_media"]
