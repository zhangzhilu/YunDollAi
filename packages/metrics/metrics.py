"""运行指标注册表：延迟分位、计数器、GPU 状态（§15.2-15.4）。

MVP 使用进程内注册表 + /api/v1/metrics 导出；后续可替换为 Prometheus。
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

LATENCY_METRICS: tuple[str, ...] = (
    "vad_end_ms",
    "stt_final_ms",
    "llm_first_token_ms",
    "llm_first_segment_ms",
    "first_segment_ms",
    "tts_ms",
    "liveact_ms",
    "mux_ms",
    "validate_ms",
    "client_canplay_ms",
    "interrupt_stop_ms",
)


@dataclass
class MetricsRegistry:
    _latencies: dict[str, deque[float]] = field(
        default_factory=lambda: defaultdict(lambda: deque(maxlen=512))
    )
    _counters: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def observe_latency(self, name: str, value_ms: float) -> None:
        with self._lock:
            self._latencies[name].append(value_ms)

    def incr(self, name: str, value: int = 1) -> None:
        with self._lock:
            self._counters[name] += value

    def snapshot(self) -> dict:
        with self._lock:
            lat = {}
            for name, values in self._latencies.items():
                if not values:
                    continue
                ordered = sorted(values)
                lat[name] = {
                    "count": len(ordered),
                    "p50": ordered[len(ordered) // 2],
                    "p95": ordered[min(int(len(ordered) * 0.95), len(ordered) - 1)],
                    "max": ordered[-1],
                }
            return {"latencies": lat, "counters": dict(self._counters)}

    def reset(self) -> None:
        with self._lock:
            self._latencies.clear()
            self._counters.clear()


registry = MetricsRegistry()


@contextmanager
def measure(metric_name: str) -> Iterator[None]:
    """上下文计时：with measure("tts_ms"): ..."""
    start = time.perf_counter()
    try:
        yield
    finally:
        registry.observe_latency(metric_name, (time.perf_counter() - start) * 1000)
