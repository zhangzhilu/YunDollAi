"""VAD 抽象：Silero VAD 实现 + 能量阈值回退实现（§7.2-7.3）。

浏览器上行 16kHz int16 单声道 PCM，20-40ms 一块；
VAD 输出 speech_started / speech_stopped 事件驱动前端状态机与 STT 分段。
"""

from __future__ import annotations

import itertools
import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class VadEvent(StrEnum):
    SPEECH_STARTED = "speech_started"
    SPEECH_STOPPED = "speech_stopped"


@dataclass
class VadConfig:
    sample_rate: int = 16000
    frame_ms: int = 30
    start_threshold: float = 0.5  # 概率阈值（Silero）或归一化能量阈值（能量法）
    end_threshold: float = 0.35
    min_speech_ms: int = 120
    min_silence_ms: int = 450  # 停话判定：连续静音超过该值 → speech_stopped
    max_speech_s: int = 30


class BaseVad:
    """VAD 接口：feed 一帧 PCM，返回事件或 None。"""

    def __init__(self, config: VadConfig, on_event: Callable[[VadEvent], None]) -> None:
        self.config = config
        self._on_event = on_event
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0
        self.last_silence_ms = 0  # 最近一次停话判定的连续静音时长（ vad_end_ms 观测用）

    def feed(self, pcm: bytes) -> VadEvent | None:
        prob = self.frame_speech_probability(pcm)
        return self._update(prob)

    def frame_speech_probability(self, pcm: bytes) -> float:
        raise NotImplementedError

    def reset(self) -> None:
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0

    def _update(self, prob: float) -> VadEvent | None:
        cfg = self.config
        event: VadEvent | None = None
        if not self._in_speech:
            if prob >= cfg.start_threshold:
                self._speech_frames += 1
                if self._speech_frames * cfg.frame_ms >= cfg.min_speech_ms:
                    self._in_speech = True
                    self._silence_frames = 0
                    event = VadEvent.SPEECH_STARTED
            else:
                self._speech_frames = 0
        else:
            if prob < cfg.end_threshold:
                self._silence_frames += 1
                if self._silence_frames * cfg.frame_ms >= cfg.min_silence_ms:
                    self._in_speech = False
                    self._speech_frames = 0
                    self.last_silence_ms = self._silence_frames * cfg.frame_ms  # 计数清零前留痕
                    self._silence_frames = 0
                    event = VadEvent.SPEECH_STOPPED
            else:
                self._silence_frames = 0
        if event is not None:
            self._on_event(event)
        return event


class EnergyVad(BaseVad):
    """无模型回退实现：短时能量 + 过零率。仅用于开发/测试环境。"""

    def frame_speech_probability(self, pcm: bytes) -> float:
        samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
        if not samples:
            return 0.0
        energy = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
        zcr = sum(1 for a, b in itertools.pairwise(samples) if (a < 0) != (b < 0)) / max(len(samples) - 1, 1)
        # 经验归一化：能量主导，过零率辅助（浊音能量高、噪声过零率高）
        score = min(energy * 12.0, 1.0) * (1.0 - min(zcr * 1.5, 0.5))
        return max(0.0, min(score, 1.0))


class SileroVad(BaseVad):
    """Silero VAD（需要 torch，运行环境：conda env speech）。"""

    def __init__(self, config: VadConfig, on_event: Callable[[VadEvent], None]) -> None:
        super().__init__(config, on_event)
        import torch  # 延迟导入：API 进程不依赖 torch

        self._torch = torch
        self._model, _ = torch.hub.load("snakers4/silero-vad", "silero_vad", trust_repo=True)
        self._model.eval()

    def frame_speech_probability(self, pcm: bytes) -> float:
        tensor = (
            self._torch.tensor(struct.unpack(f"<{len(pcm) // 2}h", pcm), dtype=self._torch.float32) / 32768.0
        )
        with self._torch.no_grad():
            return float(self._model(tensor, self.config.sample_rate).item())


def create_vad(
    config: VadConfig, on_event: Callable[[VadEvent], None], prefer_silero: bool = True
) -> BaseVad:
    """工厂：优先 Silero，无 torch 环境回退能量法。"""
    if prefer_silero:
        try:
            return SileroVad(config, on_event)
        except Exception:
            pass
    return EnergyVad(config, on_event)
