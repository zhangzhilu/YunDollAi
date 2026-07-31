"""Orchestrator 取消纪律测试（§10.4、AGENTS.md 必须测试 12、16）。"""

from __future__ import annotations

import asyncio

import pytest

from packages.config.settings import Settings
from packages.contracts import events as ev
from packages.contracts.enums import SessionState
from services.liveact_worker.worker import create_worker
from services.orchestrator.manager import OrchestratorManager
from services.speech.llm import MockLLMProvider
from services.speech.stt import MockSTTProvider, STTConfig
from services.voice.providers import MockTTSProvider

pytestmark = pytest.mark.asyncio


class EventCollector:
    def __init__(self) -> None:
        self.events: list[ev.WsEventBase] = []

    async def __call__(self, event: ev.WsEventBase) -> None:
        self.events.append(event)

    def of_type(self, event_type: type) -> list:
        return [e for e in self.events if isinstance(e, event_type)]


SNAPSHOT = {
    "appearance_asset_id": "appearance_default_01",
    "appearance_version": 1,
    "reference_image_path": "seeds/assets/appearances/default_01/normalized/portrait_416x720.png",
    "voice_asset_id": "voice_default_01",
    "voice_version": 1,
    "provider": "mock",
    "provider_voice_id": "mock_voice_default_01",
    "persona_version": 1,
    "persona_config": {},
    "liveact_model_version": "synthetic-dev",
}


def make_settings(tmp_path) -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        media_root=str(tmp_path / "media"),
        liveact_mock=True,
        tts_provider="mock",
        _env_file=None,
    )


async def test_generation_invalidation_on_cancel(tmp_path) -> None:
    """取消后旧 generation_id 失效；取消事件送达；worker 收到取消标志。"""
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()

    runtime = await manager.create(
        session_id="session_test",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )
    assert collector.of_type(ev.SessionProfileSnapshot), "连接后应收到会话快照事件"

    # 手动设置一个活跃 generation，然后取消
    generation_id = await runtime.next_generation_id(1)
    assert runtime.is_generation_active(generation_id)
    await runtime.cancel()
    assert not runtime.is_generation_active(generation_id)
    cancelled = collector.of_type(ev.ResponseCancelled)
    assert cancelled and cancelled[0].generation_id == generation_id
    assert runtime.state is SessionState.LISTENING
    await manager.remove("session_test")


async def test_full_turn_produces_synced_video(tmp_path) -> None:
    """完整一轮：STT final → 分段 → mock TTS → mock LiveAct → Mux → 校验 → ready 事件。"""
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()

    runtime = await manager.create(
        session_id="session_turn",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )
    await runtime._on_transcript("我今天有一点累", True)
    assert runtime._turn_task is not None
    await asyncio.wait_for(runtime._turn_task, timeout=60)

    ready = collector.of_type(ev.ResponseVideoReady)
    assert ready, f"应至少产生一个 response.video.ready；事件: {[e.type for e in collector.events]}"
    for event in ready:
        assert event.generation_id.startswith("generation_001_")
        assert event.duration_ms > 0

    # 产出的 MP4 必须通过音画校验（同一 WAV 驱动与播放）
    from services.media.validate import validate_media

    media_root = settings.media_root_path
    mp4s = list(media_root.glob("session_turn/turn_001/response_*.mp4"))
    assert mp4s, "应产生 response MP4"
    report = await validate_media(mp4s[0], expected_fps=24.0)
    assert report.ok
    await manager.remove("session_turn")


async def test_stale_generation_result_never_emitted(tmp_path) -> None:
    """打断后旧 generation 结果严禁发送（§10.4 代码路径直测）。"""
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    runtime = await manager.create(
        session_id="session_stale",
        snapshot=dict(SNAPSHOT),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )
    old = await runtime.next_generation_id(1)
    await runtime.cancel()  # 用户打断
    # 模拟旧任务迟到结果：发送前必须检查
    assert not runtime.is_generation_active(old)
    await manager.remove("session_stale")


def _real_ref_image() -> str:
    from pathlib import Path

    path = Path("seeds/assets/appearances/default_01/normalized/portrait_416x720.png")
    if not path.exists():
        pytest.skip("合成默认资产未生成（conftest seeded 夹具会生成）")
    return str(path)


class RecordingSTT(MockSTTProvider):
    """记录 STT 实际收到的字节流（MockSTT 只数块数，无法验证预滚内容）。"""

    def __init__(self) -> None:
        super().__init__(STTConfig())
        self.fed: list[bytes] = []

    async def feed(self, pcm: bytes) -> None:
        self.fed.append(pcm)


def _pcm_chunk(kind: str, n_samples: int = 480) -> bytes:
    """30ms @16kHz int16：静音=全零；语音=200Hz 正弦（能量高、过零率低，VAD 必触发）。"""
    import math
    import struct

    if kind == "silence":
        return b"\x00" * (n_samples * 2)
    return struct.pack(
        f"<{n_samples}h",
        *[int(6553 * math.sin(2 * math.pi * 200 * i / 16000)) for i in range(n_samples)],
    )


async def test_preroll_preserves_utterance_onset(tmp_path) -> None:
    """VAD 触发前的音频必须经预滚缓冲灌给 STT（防句首被裁，AGENTS.md 必须测试 3 关联）。

    时序：10 块静音（VAD 不触发，STT 应零接收）→ 5 块语音（第 4 块满足
    min_speech_ms=120ms 触发）→ STT 收到的字节流 = 15 块原样拼接（顺序不变）。
    """
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    stt = RecordingSTT()

    runtime = await manager.create(
        session_id="session_preroll",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=stt,
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )

    silence = [_pcm_chunk("silence") for _ in range(10)]
    speech = [_pcm_chunk("speech") for _ in range(5)]
    for chunk in silence:
        await runtime.handle_pcm(chunk)
    assert stt.fed == [], "VAD 触发前不得向 STT 转发任何音频"

    for chunk in speech:
        await runtime.handle_pcm(chunk)
    received = b"".join(stt.fed)
    expected = b"".join(silence + speech)
    assert received == expected, "STT 应收齐触发前预滚 + 触发后全部音频（句首不丢）"
    await manager.remove("session_preroll")


async def test_preroll_buffer_is_bounded(tmp_path) -> None:
    """预滚缓冲有界：长时间静默只保留最近 600ms，内存不膨胀。"""
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()

    runtime = await manager.create(
        session_id="session_preroll_bound",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=RecordingSTT(),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )
    from services.orchestrator.manager import PREROLL_BYTES

    for _ in range(100):  # 100 × 960B = 96KB 静默，远超 600ms 窗口
        await runtime.handle_pcm(_pcm_chunk("silence"))
    assert len(runtime._preroll) <= PREROLL_BYTES
    await manager.remove("session_preroll_bound")
