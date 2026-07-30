"""短句分段器（§7.4）。

策略：
- 第一段 4-12 个中文字符（约 0.6-1.5 秒），尽快形成自然完整回应；
- 后续段 10-30 个中文字符（约 1-3 秒）；
- 提交触发：句末标点、语义完整逗号、长度上限，或 350ms 无新 Token（由调用方驱动 flush）。

避免机械首句：第一段必须基于用户内容产生自然回应，禁止强制"嗯，我在听"。
"""

from __future__ import annotations

import re

#: 句末标点：出现即提交当前缓冲
SENTENCE_END = re.compile(r"[。！？!?；;…]")
#: 语义完整逗号：缓冲达到最小长度后可提交
CLAUSE_BREAK = re.compile(r"[，,、：:]")

CJK_RE = re.compile(r"[一-鿿]")
ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def _eff_len(text: str) -> float:
    """有效长度：CJK 计 1，拉丁字母/数字计 0.5（混合文本不破坏自然句）。"""
    cjk = len(CJK_RE.findall(text))
    latin = len(ALNUM_RE.findall(text))
    return cjk + latin * 0.5


class SentenceSegmenter:
    """流式 Token 增量分段。

    用法：每个 LLM token 调用 push()，返回 0..n 个可提交短句；
    LLM 结束后调用 flush() 取走残余文本。
    """

    def __init__(
        self,
        first_min: int = 4,
        first_max: int = 12,
        later_min: int = 10,
        later_max: int = 30,
    ) -> None:
        self.first_min = first_min
        self.first_max = first_max
        self.later_min = later_min
        self.later_max = later_max
        self._buffer = ""
        self._emitted = 0

    @property
    def _is_first(self) -> bool:
        return self._emitted == 0

    def push(self, token: str) -> list[str]:
        self._buffer += token
        return self._drain()

    def flush(self) -> list[str]:
        """LLM 流结束或 350ms 无新 Token 时调用，强制提交残余文本。"""
        out: list[str] = []
        if self._buffer.strip():
            out.append(self._buffer.strip())
            self._emitted += 1
        self._buffer = ""
        return out

    def reset(self) -> None:
        self._buffer = ""
        self._emitted = 0

    # ---- 内部 ----

    def _limits(self) -> tuple[int, int]:
        return (self.first_min, self.first_max) if self._is_first else (self.later_min, self.later_max)

    def _drain(self) -> list[str]:
        out: list[str] = []
        while True:
            cut = self._find_cut()
            if cut is None:
                break
            segment = self._buffer[:cut].strip()
            self._buffer = self._buffer[cut:]
            if segment:
                out.append(segment)
                self._emitted += 1
        return out

    def _find_cut(self) -> int | None:
        buf = self._buffer
        if not buf:
            return None
        min_len, max_len = self._limits()

        # 1) 句末标点：缓冲达到最小长度即提交（首段允许更短，避免拖沓）
        for idx, ch in enumerate(buf):
            if SENTENCE_END.match(ch) and _eff_len(buf[: idx + 1]) >= min_len:
                return idx + 1

        # 2) 长度硬上限：优先在最近的自然断点截断
        if _eff_len(buf) >= max_len:
            cut = self._last_break_before(max_len)
            return cut if cut is not None else self._cjk_cut_index(max_len)

        # 3) 语义完整逗号：仅在已经达到最大长度一半以上时提交，避免碎片化
        for idx, ch in enumerate(buf):
            if CLAUSE_BREAK.match(ch) and _eff_len(buf[: idx + 1]) >= max(min_len, max_len // 2):
                return idx + 1
        return None

    def _last_break_before(self, max_cjk: int) -> int | None:
        count = 0
        last: int | None = None
        for idx, ch in enumerate(self._buffer):
            if CJK_RE.match(ch):
                count += 1
                if count > max_cjk:
                    break
            if (SENTENCE_END.match(ch) or CLAUSE_BREAK.match(ch)) and count >= 2:
                last = idx + 1
        return last

    def _cjk_cut_index(self, max_cjk: int) -> int:
        count = 0
        for idx, ch in enumerate(self._buffer):
            if CJK_RE.match(ch):
                count += 1
                if count >= max_cjk:
                    return idx + 1
        return len(self._buffer)
