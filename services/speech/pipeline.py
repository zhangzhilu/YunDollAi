"""单轮对话流水线：STT final → LLM 流式 → 分段 → 情绪 → 回调（§7.3）。

Orchestrator 为每个 (session_id, turn_id, generation_id) 创建一个 TurnPipeline；
任何输出回调前必须已由调用方校验 generation_id 仍有效。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from packages.contracts.api import EmotionPlan
from packages.logging.logging import get_logger
from packages.metrics.metrics import registry
from services.speech.emotion import EmotionPlanner
from services.speech.llm import ChatMessage, ConversationMemory, LLMProvider, Persona
from services.speech.segmenter import SentenceSegmenter

logger = get_logger(__name__)

SegmentCallback = Callable[[EmotionPlan], Awaitable[None]]


@dataclass
class TurnPipeline:
    """把一轮用户输入转换为若干带情绪的自然短句。"""

    llm: LLMProvider
    persona: Persona
    memory: ConversationMemory
    emotion_planner: EmotionPlanner = field(default_factory=EmotionPlanner)
    segmenter: SentenceSegmenter = field(default_factory=SentenceSegmenter)
    flush_interval_ms: int = 350

    async def run(
        self,
        user_text: str,
        on_segment: SegmentCallback,
        should_continue: Callable[[], bool],
    ) -> str:
        """执行一轮；should_continue 为 False（generation 已失效）时立即停止。

        返回完整回复文本（用于记忆与审计）。
        """
        import time

        self.segmenter.reset()
        self.memory.add("user", user_text)
        messages = [
            ChatMessage(role="system", content=self.persona.build_system_prompt()),
            *self.memory.history(),
        ]

        full_reply: list[str] = []
        pending_tokens: list[str] = []
        first_token_at: float | None = None
        started = time.perf_counter()

        async def emit(text: str) -> None:
            plan = self.emotion_planner.plan(text, user_text)
            await on_segment(plan)

        try:
            stream = self.llm.stream_chat(messages)
            flush_task: asyncio.Task | None = None
            async for token in stream:
                if not should_continue():
                    logger.info("turn.aborted", reason="generation_invalidated")
                    break
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                    registry.observe_latency("llm_first_token_ms", (first_token_at - started) * 1000)
                full_reply.append(token)
                for segment in self.segmenter.push(token):
                    if not should_continue():
                        break
                    registry.observe_latency("llm_first_segment_ms", (time.perf_counter() - started) * 1000)
                    await emit(segment)
                else:
                    # 350ms 无新 token 的 flush 由外层调度；这里在流自然间隔时处理
                    if flush_task is None and pending_tokens:
                        flush_task = asyncio.create_task(asyncio.sleep(self.flush_interval_ms / 1000))
                    continue
                break
            # 流结束：提交残余
            for segment in self.segmenter.flush():
                if not should_continue():
                    break
                await emit(segment)
        except asyncio.CancelledError:
            logger.info("turn.cancelled")
            raise

        reply = "".join(full_reply).strip()
        if reply:
            self.memory.add("assistant", reply)
        return reply
