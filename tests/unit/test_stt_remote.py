"""RemoteSTTProvider 合同测试：finish() 必须把裸 PCM 包成合法 WAV 再上传。"""

from __future__ import annotations

import io
import wave
from typing import ClassVar

import pytest

from services.speech.stt import RemoteSTTProvider, STTConfig

PCM_16K_INT16 = b"\x01\x02\x03\x04" * 1600  # 模拟 0.2s 的 16kHz int16 单声道 PCM


class _FakeResponse:
    status_code = 200

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return {"text": "你好"}


class _FakeClient:
    """拦截 httpx.AsyncClient 的 post，记录实际上传内容。"""

    captured: ClassVar[dict] = {}

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc) -> None:
        pass

    async def post(self, url: str, headers: dict, files: dict, data: dict) -> _FakeResponse:
        _FakeClient.captured = {"url": url, "files": files, "data": data}
        return _FakeResponse()


@pytest.mark.asyncio
async def test_finish_wraps_pcm_in_wav_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    provider = RemoteSTTProvider(STTConfig(provider="remote", base_url="http://127.0.0.1:10096"))
    transcripts: list[tuple[str, bool]] = []

    async def on_transcript(text: str, is_final: bool) -> None:
        transcripts.append((text, is_final))

    await provider.start(on_transcript)
    await provider.feed(PCM_16K_INT16)
    await provider.finish()

    # 转录回调正常触发
    assert transcripts == [("你好", True)]

    # 上传的是合法 WAV：RIFF 头、16kHz、int16、单声道，且载荷与原始 PCM 一致
    sent = _FakeClient.captured["files"]["file"][1]
    assert sent[:4] == b"RIFF", "上传内容缺少 WAV 头（裸 PCM 与 audio/wav MIME 不符）"
    with wave.open(io.BytesIO(sent), "rb") as wav:
        assert wav.getframerate() == 16000
        assert wav.getsampwidth() == 2
        assert wav.getnchannels() == 1
        assert wav.readframes(wav.getnframes()) == PCM_16K_INT16
    assert _FakeClient.captured["data"]["language"] == "zh-CN"
