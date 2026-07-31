"""VAD 单元测试：能量法状态机（speech_started / speech_stopped）。"""

import struct

from services.speech.vad import EnergyVad, VadConfig, VadEvent


def pcm_frame(amplitude: int, samples: int = 480) -> bytes:
    """生成 30ms@16kHz 的方波（语音样）或静音帧。"""
    if amplitude == 0:
        return b"\x00" * samples * 2
    return struct.pack(f"<{samples}h", *([amplitude, -amplitude] * (samples // 2)))


def test_energy_vad_start_and_stop() -> None:
    events: list[VadEvent] = []
    vad = EnergyVad(VadConfig(min_speech_ms=60, min_silence_ms=90), events.append)

    assert vad.feed(pcm_frame(0)) is None
    # 连续 2 帧高能量 → speech_started
    vad.feed(pcm_frame(8000))
    assert vad.feed(pcm_frame(8000)) is VadEvent.SPEECH_STARTED
    # 语音中
    assert vad.feed(pcm_frame(8000)) is None
    # 连续 3 帧静音 → speech_stopped
    vad.feed(pcm_frame(0))
    vad.feed(pcm_frame(0))
    assert vad.feed(pcm_frame(0)) is VadEvent.SPEECH_STOPPED
    assert events == [VadEvent.SPEECH_STARTED, VadEvent.SPEECH_STOPPED]


def test_short_noise_burst_does_not_trigger_start() -> None:
    events: list[VadEvent] = []
    vad = EnergyVad(VadConfig(min_speech_ms=120, frame_ms=30), events.append)
    vad.feed(pcm_frame(9000))
    vad.feed(pcm_frame(0))
    vad.feed(pcm_frame(0))
    assert events == []


def test_last_silence_ms_recorded_on_stop() -> None:
    """停话判定时的连续静音时长必须留痕（manager 的 vad_end_ms 观测数据源）。"""
    vad = EnergyVad(VadConfig(min_speech_ms=60, min_silence_ms=90), lambda _e: None)
    vad.feed(pcm_frame(8000))
    assert vad.feed(pcm_frame(8000)) is VadEvent.SPEECH_STARTED
    vad.feed(pcm_frame(0))
    vad.feed(pcm_frame(0))
    assert vad.feed(pcm_frame(0)) is VadEvent.SPEECH_STOPPED
    assert vad.last_silence_ms == 90  # 3 帧 × 30ms，计数清零前留痕
    # 新一轮语音不冲掉留痕（下次停话才更新）
    vad.feed(pcm_frame(8000))
    vad.feed(pcm_frame(8000))
    assert vad.last_silence_ms == 90
