"""TTS Provider 接口与实现（§6.8）。

- MockTTSProvider：无密钥环境跑通全链路（合成占位音，明确标注）；
- RemoteTTSProvider：OpenAI 兼容 / 通用 HTTP TTS 服务；
- Qwen3TTSProvider：本地可选（独立 conda env，经 HTTP 微服务调用，避免争抢 GPU 显存管理）。
"""

from __future__ import annotations

import abc
import math
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from packages.contracts.errors import AppError, ErrorCode
from packages.logging.logging import get_logger

logger = get_logger(__name__)


@dataclass
class ProviderHealth:
    ok: bool
    detail: str = ""


@dataclass
class Voice:
    voice_id: str
    name: str
    language: str = "zh-CN"
    tags: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class VoiceCandidate:
    voice_id: str
    description: str
    sample_text: str = ""


@dataclass
class Audio:
    wav_path: Path
    duration_ms: int
    sample_rate: int = 48000
    # 2026-08-01：增加延迟字段供 DEBUG 瀑布图定位瓶颈（用户报"视频断续+延迟大"）
    first_byte_ms: float | None = None  # HTTP 请求→首字节延迟
    request_total_ms: float | None = None  # 全程（与 tts_ms 等价；冗余字段方便观察）


class TTSProvider(abc.ABC):
    """TTS Provider 接口（§6.8）。子类必须声明 capabilities。"""

    name: ClassVar[str] = "base"
    capabilities: ClassVar[dict[str, bool]] = {
        "preset": False,
        "voice_design": False,
        "voice_clone": False,
        "delete_remote_voice": False,
        "emotion_control": False,
        "streaming": False,
    }

    def require_capability(self, capability: str) -> None:
        if not self.capabilities.get(capability, False):
            raise AppError(
                ErrorCode.PROVIDER_CAPABILITY_UNSUPPORTED,
                f"Provider {self.name} 不支持能力 {capability}",
                http_status=409,
            )

    @abc.abstractmethod
    async def health(self) -> ProviderHealth: ...

    @abc.abstractmethod
    async def list_voices(self) -> list[Voice]: ...

    @abc.abstractmethod
    async def preview(self, voice_id: str, text: str) -> Audio: ...

    @abc.abstractmethod
    async def design_voice(self, description: str) -> list[VoiceCandidate]:
        self.require_capability("voice_design")
        raise NotImplementedError

    @abc.abstractmethod
    async def create_voice_clone(self, audio: Path, ref_text: str, consent: dict) -> Voice:
        self.require_capability("voice_clone")
        raise NotImplementedError

    @abc.abstractmethod
    async def synthesize(self, text: str, voice_id: str, emotion: str, request_id: str) -> Audio: ...

    @abc.abstractmethod
    async def delete_voice(self, voice_id: str) -> None:
        self.require_capability("delete_remote_voice")
        raise NotImplementedError


def synth_tone_wav(out_path: Path, text: str, base_hz: float = 440.0, rate: int = 48000) -> int:
    """合成占位语音：按文本长度产生音节化音调序列（明确非人声）。返回时长 ms。"""
    syllables = max(len(text) // 2, 2)
    duration_s = min(0.28 * syllables + 0.4, 12.0)
    frames = int(rate * duration_s)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        data = bytearray()
        for i in range(frames):
            t = i / rate
            syllable_idx = int(t / 0.28)
            pitch = base_hz * (1.0 + 0.08 * math.sin(syllable_idx * 1.7))
            envelope = max(0.0, math.sin(math.pi * (t % 0.28) / 0.28)) ** 0.7
            sample = (
                math.sin(2 * math.pi * pitch * t) * 0.5
                + math.sin(2 * math.pi * pitch * 2.01 * t) * 0.3
                + math.sin(2 * math.pi * pitch * 2.98 * t) * 0.2
            )
            data += struct.pack("<h", int(sample * envelope * 11000))
        wav.writeframes(bytes(data))
    return int(duration_s * 1000)


class MockTTSProvider(TTSProvider):
    """合成占位 Provider：声明 preset 能力，用于无密钥开发与测试。"""

    name: ClassVar[str] = "mock"
    capabilities: ClassVar[dict[str, bool]] = {
        "preset": True,
        "voice_design": True,
        "voice_clone": True,
        "delete_remote_voice": True,
        "emotion_control": True,
        "streaming": False,
    }

    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        self._clones: dict[str, Voice] = {}

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, detail="mock provider（合成占位音）")

    async def list_voices(self) -> list[Voice]:
        return [
            Voice("mock_voice_default_01", "小芸·默认声（合成占位）", tags=["温柔", "默认"]),
            Voice("mock_voice_fallback_01", "备用·低语声（合成占位）", tags=["备用"]),
        ]

    async def preview(self, voice_id: str, text: str) -> Audio:
        base = 520.0 if "default" in voice_id else 330.0
        out = self.work_dir / "previews" / f"{voice_id}_{abs(hash(text)) % 99999}.wav"
        duration = synth_tone_wav(out, text, base_hz=base)
        return Audio(wav_path=out, duration_ms=duration, first_byte_ms=None, request_total_ms=None)

    async def design_voice(self, description: str) -> list[VoiceCandidate]:
        self.require_capability("voice_design")
        return [VoiceCandidate(f"mock_design_{abs(hash(description)) % 9999}", description)]

    async def create_voice_clone(self, audio: Path, ref_text: str, consent: dict) -> Voice:
        self.require_capability("voice_clone")
        voice = Voice(f"mock_clone_{abs(hash((str(audio), ref_text))) % 99999}", "克隆声（合成占位）")
        self._clones[voice.voice_id] = voice
        return voice

    async def synthesize(self, text: str, voice_id: str, emotion: str, request_id: str) -> Audio:
        base = 520.0 if "default" in voice_id else 330.0
        if emotion == "happy":
            base *= 1.12
        elif emotion in {"sad", "concerned"}:
            base *= 0.9
        out = self.work_dir / "tts" / f"{request_id}.wav"
        duration = synth_tone_wav(out, text, base_hz=base)
        return Audio(wav_path=out, duration_ms=duration, first_byte_ms=None, request_total_ms=None)

    async def delete_voice(self, voice_id: str) -> None:
        self.require_capability("delete_remote_voice")
        self._clones.pop(voice_id, None)


class RemoteTTSProvider(TTSProvider):
    """远程 TTS（OpenAI 兼容 /v1/audio/speech 或自定义端点）。"""

    name: ClassVar[str] = "remote"
    capabilities: ClassVar[dict[str, bool]] = {
        "preset": True,
        "voice_design": False,
        "voice_clone": False,
        "delete_remote_voice": False,
        "emotion_control": True,
        "streaming": False,
    }

    def __init__(self, base_url: str, api_key: str, model: str, work_dir: Path) -> None:
        from packages.config.settings import is_loopback_url

        if not api_key and not is_loopback_url(base_url):
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "TTS_API_KEY 未配置（阻塞项 B3）", http_status=503)
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.work_dir = work_dir

    async def health(self) -> ProviderHealth:
        import httpx

        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=10) as client:
                # 本地微服务免密钥：空 key 不发 Authorization（httpx 拒绝非法空 Bearer）
                headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
                resp = await client.get("/v1/models", headers=headers)
            return ProviderHealth(ok=resp.status_code == 200, detail=f"HTTP {resp.status_code}")
        except Exception as exc:
            return ProviderHealth(ok=False, detail=str(exc))

    async def list_voices(self) -> list[Voice]:
        return []  # 由 Seed/管理端维护；Provider 列表能力按具体服务扩展

    async def preview(self, voice_id: str, text: str) -> Audio:
        return await self.synthesize(text, voice_id, "neutral", f"preview_{abs(hash(text)) % 99999}")

    async def design_voice(self, description: str) -> list[VoiceCandidate]:
        self.require_capability("voice_design")
        raise NotImplementedError

    async def create_voice_clone(self, audio: Path, ref_text: str, consent: dict) -> Voice:
        self.require_capability("voice_clone")
        raise NotImplementedError

    async def synthesize(self, text: str, voice_id: str, emotion: str, request_id: str) -> Audio:
        import httpx
        import time as _time

        out = self.work_dir / "tts" / f"{request_id}.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        t0 = _time.perf_counter()
        first_byte_ms: float | None = None
        async with httpx.AsyncClient(base_url=self.base_url, timeout=60) as client:
            # 用 stream() 拿到首字节时延（首字节 = TTS 模型开始吐音）
            async with client.stream(
                "POST",
                "/v1/audio/speech",
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                json={"model": self.model, "voice": voice_id, "input": text, "response_format": "wav"},
            ) as resp:
                resp.raise_for_status()
                # 累积 + 首字节
                chunks: list[bytes] = []
                async for chunk in resp.aiter_bytes():
                    if not chunks:
                        first_byte_ms = (_time.perf_counter() - t0) * 1000
                    chunks.append(chunk)
                content = b"".join(chunks)
        out.write_bytes(content)
        duration_ms = _wav_duration_ms(out)
        return Audio(
            wav_path=out,
            duration_ms=duration_ms,
            first_byte_ms=first_byte_ms,
            request_total_ms=(_time.perf_counter() - t0) * 1000,
        )

    async def delete_voice(self, voice_id: str) -> None:
        self.require_capability("delete_remote_voice")
        raise NotImplementedError


def _wav_duration_ms(path: Path) -> int:
    with wave.open(str(path), "rb") as wav:
        return int(wav.getnframes() / wav.getframerate() * 1000)


def create_tts_provider(
    provider: str, base_url: str, api_key: str, model: str, work_dir: Path
) -> TTSProvider:
    if provider == "mock":
        return MockTTSProvider(work_dir)
    if provider == "remote":
        return RemoteTTSProvider(base_url, api_key, model, work_dir)
    raise ValueError(f"未知 TTS provider: {provider}")
