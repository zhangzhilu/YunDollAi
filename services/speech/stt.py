"""STT Provider 抽象与实现（§7.3）。

业务层只依赖 STTProvider 接口；Provider 通过工厂按配置创建。
partial/final 转录通过回调流出，final 触发后续 LLM 轮次。
"""

from __future__ import annotations

import abc
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

TranscriptCallback = Callable[[str, bool], Awaitable[None]]  # (text, is_final)


@dataclass
class STTConfig:
    provider: str = "mock"
    language: str = "zh-CN"
    base_url: str = ""
    api_key: str = ""


class STTProvider(abc.ABC):
    """流式语音识别接口。"""

    @abc.abstractmethod
    async def start(self, on_transcript: TranscriptCallback) -> None:
        """开始一次识别会话。"""

    @abc.abstractmethod
    async def feed(self, pcm: bytes) -> None:
        """投喂 16kHz int16 单声道 PCM 块。"""

    @abc.abstractmethod
    async def finish(self) -> None:
        """语音结束（VAD speech_stopped），强制输出 final。"""

    @abc.abstractmethod
    async def close(self) -> None: ...


class MockSTTProvider(STTProvider):
    """测试用：把 feed 的字节数累积为占位文本；仅用于无密钥环境跑通链路。"""

    def __init__(self, config: STTConfig) -> None:
        self.config = config
        self._cb: TranscriptCallback | None = None
        self._chunks = 0

    async def start(self, on_transcript: TranscriptCallback) -> None:
        self._cb = on_transcript
        self._chunks = 0

    async def feed(self, pcm: bytes) -> None:
        self._chunks += 1
        if self._cb and self._chunks % 5 == 0:
            await self._cb(f"[mock 识别中 {self._chunks} 块]", False)

    async def finish(self) -> None:
        if self._cb:
            await self._cb("这是 mock STT 的最终转录文本。", True)

    async def close(self) -> None:
        self._cb = None


class RemoteSTTProvider(STTProvider):
    """远程 STT（OpenAI 兼容 / Paraformer 服务等），按 STT_BASE_URL 对接。"""

    def __init__(self, config: STTConfig) -> None:
        self.config = config
        self._buffer = bytearray()
        self._cb: TranscriptCallback | None = None

    async def start(self, on_transcript: TranscriptCallback) -> None:
        self._cb = on_transcript
        self._buffer.clear()

    async def feed(self, pcm: bytes) -> None:
        self._buffer.extend(pcm)

    async def finish(self) -> None:
        """MVP：整段提交识别（短轮次延迟可接受）；流式升级留待后续。"""
        import io
        import wave

        import httpx

        if not self._cb or not self._buffer:
            return
        # feed() 合同是裸 16kHz int16 单声道 PCM；上传前必须包 WAV 头，
        # 否则服务端按标准 WAV 解析会失败（Qwen3-ASR 微服务虽兼容裸 PCM，但
        # 合同应对齐 OpenAI Whisper API，保证可换到任意第三方服务）。
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(bytes(self._buffer))
        async with httpx.AsyncClient(base_url=self.config.base_url, timeout=30) as client:
            resp = await client.post(
                "/v1/audio/transcriptions",
                # 本地微服务免密钥：空 key 不发 Authorization（httpx 拒绝非法空 Bearer）
                headers={"Authorization": f"Bearer {self.config.api_key}"} if self.config.api_key else {},
                files={"file": ("audio.wav", wav_buf.getvalue(), "audio/wav")},
                data={"language": self.config.language},
            )
            resp.raise_for_status()
            text = resp.json().get("text", "")
        await self._cb(text, True)

    async def close(self) -> None:
        self._cb = None
        self._buffer.clear()


def create_stt_provider(config: STTConfig) -> STTProvider:
    if config.provider == "mock":
        return MockSTTProvider(config)
    if config.provider == "paraformer-local":
        # 2026-08-01：FunASR Paraformer 走本地 HTTP 微服务 :10095；复用通用 RemoteSTTProvider，
        # base_url 用 settings.funasr_server_url 而非 STT_BASE_URL（避免与旧 Qwen3-ASR 配置冲突）。
        from packages.config.settings import get_settings

        s = get_settings()
        cfg = STTConfig(
            provider="paraformer-local",
            language=config.language,
            base_url=s.funasr_server_url,
            api_key="",
        )
        return RemoteSTTProvider(cfg)
    if config.provider in {"remote", "paraformer", "openai_compatible"}:
        return RemoteSTTProvider(config)
    raise ValueError(f"未知 STT provider: {config.provider}")
