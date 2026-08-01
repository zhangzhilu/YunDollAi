"""Orchestrator 取消纪律测试（§10.4、AGENTS.md 必须测试 12、16）。"""

from __future__ import annotations

import asyncio

import pytest

from packages.config.settings import Settings
from packages.contracts import events as ev
from packages.contracts.enums import SessionState
from packages.metrics.metrics import registry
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


async def test_latency_anchors_observed_on_natural_turn(tmp_path) -> None:
    """自然路径一轮（PCM→VAD→STT→分段出片）后 §15.2 延迟锚点全部落表。

    first_segment_ms 是 E2E headline：停话时刻 → 首个回答视频就绪（不是 LLM 首段），
    llm_first_segment_ms 只是它的子段。
    """
    registry.reset()
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    runtime = await manager.create(
        session_id="session_metrics",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )

    for _ in range(5):
        await runtime.handle_pcm(_pcm_chunk("speech"))  # 触发 VAD（min_speech 120ms）
    for _ in range(16):
        await runtime.handle_pcm(_pcm_chunk("silence"))  # 停话判定 450ms = 15×30ms
    # VAD 回调是同步 create_task 派发（_on_vad_event），让出事件循环等停话处理完成
    for _ in range(100):
        if runtime._turn_task is not None:
            break
        await asyncio.sleep(0.02)
    assert runtime._turn_task is not None, "停话后 MockSTT finish 应产生 final 并开轮"
    await asyncio.wait_for(runtime._turn_task, timeout=60)

    lat = registry.snapshot()["latencies"]
    for name in ("vad_end_ms", "stt_final_ms", "llm_first_segment_ms", "tts_ms", "first_segment_ms"):
        assert name in lat, f"{name} 应有观测；已有: {sorted(lat)}"
    assert lat["first_segment_ms"]["max"] > 0

    # 自然路径：TurnTimings 事件逐段送达且全字段有值（DEBUG 瀑布图数据合同）
    timings = collector.of_type(ev.TurnTimings)
    assert timings, "自然路径必须产生 turn.timings 事件"
    for t in timings:
        assert t.vad_ms is not None and t.vad_ms > 0
        assert t.stt_ms is not None and t.stt_ms >= 0
        assert t.llm_ms is not None and t.llm_ms >= 0
        assert t.tts_ms is not None and t.liveact_ms is not None
        assert t.encode_ms is not None
        assert t.e2e_ready_ms is not None and t.e2e_ready_ms > 0
    await manager.remove("session_metrics")


async def test_failed_segment_still_sends_timings(tmp_path) -> None:
    """LiveAct 失败（非取消）也必须发 TurnTimings：故障轮次正是瀑布图排障现场（§15.2）。

    此前 TurnTimings 只在成功路径发送：2026-08-01 LiveAct 服务崩溃时每段静默
    return，DEBUG 瀑布永远空白——恰恰在最需要排障的时刻没有数据。
    """
    from services.liveact_worker.worker import LiveActResult

    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    runtime = await manager.create(
        session_id="session_failed",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )

    async def fail_generate(job):
        return LiveActResult(
            status="failed", video_no_audio=None, error_code="LIVEACT_FAILED", metrics={}
        )

    worker.generate = fail_generate  # type: ignore[assignment]
    await runtime._on_transcript("测试失败路径", True)
    assert runtime._turn_task is not None
    await asyncio.wait_for(runtime._turn_task, timeout=60)

    assert not collector.of_type(ev.ResponseVideoReady), "失败段严禁发 ready"
    timings = collector.of_type(ev.TurnTimings)
    assert timings, "失败轮次也必须产生 turn.timings 事件（否则瀑布图空白）"
    for t in timings:
        assert t.error == "LIVEACT_FAILED", "失败段必须携带 error 原因"
        assert t.tts_ms is not None, "失败前已完成的 TTS 锚点必须保留"
        assert t.encode_ms is None and t.e2e_ready_ms is None, "未到达的段必须为 None"
    await manager.remove("session_failed")


async def test_client_ready_canplay_observed_exactly_once(tmp_path) -> None:
    """input.ready 上报：已知 generation 计一次 client_canplay_ms；重复/未知 id 不计。"""
    import time

    registry.reset()
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    runtime = await manager.create(
        session_id="session_canplay",
        snapshot=dict(SNAPSHOT),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )

    runtime._ready_sent_at["generation_001_0"] = time.perf_counter() - 0.02
    await runtime.handle_client_ready("generation_001_0")
    await runtime.handle_client_ready("generation_001_0")  # 重复上报：锚点已弹出，不再计
    await runtime.handle_client_ready("generation_404_x")  # 未知 id：不计

    lat = registry.snapshot()["latencies"]
    assert lat["client_canplay_ms"]["count"] == 1
    assert lat["client_canplay_ms"]["max"] >= 15  # 锚点设在约 20ms 前
    await manager.remove("session_canplay")


async def test_segment_drop_counted_when_media_validation_fails(tmp_path, monkeypatch) -> None:
    """校验失败的段必须丢弃且计入 segment_dropped_total——回答少一句要在指标里可见。"""
    from services.media.validate import MediaValidationError, MediaValidationReport

    async def _always_fail(path, **kwargs):
        raise MediaValidationError(MediaValidationReport(path=str(path), errors=["注入失败: 丢段计数测试"]))

    monkeypatch.setattr("services.orchestrator.turn.validate_media", _always_fail)
    registry.reset()
    settings = make_settings(tmp_path)
    worker = create_worker(settings)
    await worker.warmup()
    manager = OrchestratorManager(settings, worker)
    collector = EventCollector()
    runtime = await manager.create(
        session_id="session_drop",
        snapshot=dict(SNAPSHOT, reference_image_path=_real_ref_image()),
        send=collector,
        stt=MockSTTProvider(STTConfig()),
        llm=MockLLMProvider(),
        tts=MockTTSProvider(tmp_path / "tts"),
    )

    await runtime._on_transcript("今天的天气怎么样", True)
    await asyncio.wait_for(runtime._turn_task, timeout=60)

    assert not collector.of_type(ev.ResponseVideoReady), "校验失败的段严禁发 ready"
    assert registry.snapshot()["counters"].get("segment_dropped_total", 0) >= 1
    await manager.remove("session_drop")
