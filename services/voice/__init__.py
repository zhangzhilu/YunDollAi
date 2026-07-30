"""声音服务：TTS Provider 抽象、试听、克隆、设计、删除（§6）。

业务层只依赖 TTSProvider 接口；Provider 必须声明 capabilities，
业务层不得调用未声明支持的能力（§6.3 能力门禁）。
"""

from services.voice.providers import (
    Audio,
    ProviderHealth,
    TTSProvider,
    Voice,
    VoiceCandidate,
    create_tts_provider,
)

__all__ = [
    "Audio",
    "ProviderHealth",
    "TTSProvider",
    "Voice",
    "VoiceCandidate",
    "create_tts_provider",
]
