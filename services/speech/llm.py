"""LLM Provider 抽象：OpenAI 兼容流式接口 + Mock（§7.3）。

输出为 token 增量流，交由 SentenceSegmenter 分段；
取消通过 asyncio.CancelledError 传播（用户打断时取消任务即可）。
"""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator
from dataclasses import dataclass, field


@dataclass
class LLMConfig:
    provider: str = "mock"
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    temperature: float = 0.7
    max_tokens: int = 220  # 限制回答长度，控制 LiveAct 生成成本
    reasoning_effort: str = "low"  # kimi-k3 等推理模型：压低思考量，避免思考 token 吃光 max_tokens 导致空回复；空字符串表示不传


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str


@dataclass
class Persona:
    display_name: str = "小芸"
    user_nickname: str = "你"
    language: str = "zh-CN"
    reply_style: str = "gentle"
    system_prompt: str | None = None

    def build_system_prompt(self) -> str:
        if self.system_prompt:
            return self.system_prompt
        return (
            f"你是{self.display_name}，一位温柔体贴的中文数字伙伴。"
            f"用自然口语化的中文短句回答{self.user_nickname}，每次回答不超过三句话，"
            "像真实聊天一样有情绪，不要使用列表和markdown。"
        )


@dataclass
class ConversationMemory:
    """单会话短期记忆（MVP：内存滑动窗口）。"""

    max_turns: int = 12
    messages: list[ChatMessage] = field(default_factory=list)

    def add(self, role: str, content: str) -> None:
        self.messages.append(ChatMessage(role=role, content=content))
        if len(self.messages) > self.max_turns * 2:
            self.messages = self.messages[-self.max_turns * 2 :]

    def history(self) -> list[ChatMessage]:
        return list(self.messages)


class LLMProvider(abc.ABC):
    @abc.abstractmethod
    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        """流式产出 token；调用方负责取消。"""


class MockLLMProvider(LLMProvider):
    """无密钥环境跑通链路：按输入生成自然的短回复。"""

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        user_text = next((m.content for m in reversed(messages) if m.role == "user"), "")
        reply = self._compose(user_text)
        for ch in reply:
            yield ch

    @staticmethod
    def _compose(user_text: str) -> str:
        if any(k in user_text for k in ("累", "难受", "压力")):
            return "听起来你今天真的很累。要不要先坐下来喝口水，慢慢跟我说说？我在这儿陪着你。"
        if any(k in user_text for k in ("开心", "高兴", "太好了")):
            return "真的吗？太好了！听到你开心我也跟着开心起来了，快跟我讲讲是什么好事。"
        if any(k in user_text for k in ("你是谁", "名字")):
            return "我是小芸呀，你的数字伙伴。开心或者不开心的时候，都可以来找我聊天。"
        return "嗯，我在认真听你说。这件事后来怎么样了？再多跟我讲一点吧。"


class OpenAICompatibleLLM(LLMProvider):
    """OpenAI 兼容流式 Chat Completions（httpx SSE）。"""

    def __init__(self, config: LLMConfig) -> None:
        if not config.api_key:
            raise ValueError("LLM_API_KEY 未配置（阻塞项 B3，见 docs/implementation-plan.md）")
        self.config = config

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        import httpx

        payload = {
            "model": self.config.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": True,
        }
        if self.config.reasoning_effort:
            payload["reasoning_effort"] = self.config.reasoning_effort
        async with (
            httpx.AsyncClient(base_url=self.config.base_url, timeout=60) as client,
            client.stream(
                "POST",
                "/v1/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.config.api_key}"},
            ) as resp,
        ):
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                import json

                delta = json.loads(data)["choices"][0].get("delta", {})
                if content := delta.get("content"):
                    yield content


def create_llm_provider(config: LLMConfig) -> LLMProvider:
    if config.provider == "mock" or not config.api_key:
        return MockLLMProvider()
    return OpenAICompatibleLLM(config)
