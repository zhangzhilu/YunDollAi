"""情绪规划器（§7.5）。

输入用户文本与 AI 回复草稿，输出固定情绪集合内的结构化计划，
同时映射到 TTS 指令、LiveAct Prompt 与即时反馈素材键。
"""

from __future__ import annotations

import re

from packages.contracts.api import EmotionPlan
from packages.contracts.enums import Emotion

#: 情绪 → TTS 声音风格 / LiveAct 表情提示 / 反馈微动作
EMOTION_MAPPINGS: dict[Emotion, dict[str, str]] = {
    Emotion.NEUTRAL: {"voice_style": "neutral", "expression": "neutral", "micro_action": "blink"},
    Emotion.GENTLE: {"voice_style": "soft", "expression": "gentle_smile", "micro_action": "slight_head_tilt"},
    Emotion.HAPPY: {"voice_style": "bright", "expression": "happy_smile", "micro_action": "nod"},
    Emotion.SHY: {"voice_style": "soft_low", "expression": "shy_smile", "micro_action": "look_away"},
    Emotion.CONCERNED: {
        "voice_style": "soft",
        "expression": "gentle_concern",
        "micro_action": "slight_head_tilt",
    },
    Emotion.SAD: {"voice_style": "low", "expression": "sad_soft", "micro_action": "slow_blink"},
    Emotion.SURPRISED: {"voice_style": "bright_high", "expression": "surprised", "micro_action": "head_up"},
    Emotion.PLAYFUL: {"voice_style": "playful", "expression": "playful_grin", "micro_action": "wink"},
}

_RULES: list[tuple[re.Pattern[str], Emotion]] = [
    (re.compile(r"累|难受|不舒服|压力|焦虑|失眠|病|疼"), Emotion.CONCERNED),
    (re.compile(r"伤心|难过|哭|失恋|委屈"), Emotion.SAD),
    (re.compile(r"开心|高兴|太好了|棒|哈哈|嘻嘻|成功"), Emotion.HAPPY),
    (re.compile(r"喜欢|爱|想你|害羞|脸红"), Emotion.SHY),
    (re.compile(r"什么|真的吗|哇|居然|竟然"), Emotion.SURPRISED),
    (re.compile(r"逗|玩笑|调皮|捣蛋|嘿嘿"), Emotion.PLAYFUL),
    (re.compile(r"晚安|早安|吃饭|冷|热|天气"), Emotion.GENTLE),
]


class EmotionPlanner:
    """规则版情绪规划：MVP 用轻量规则，后续可替换为 LLM 辅助分类。"""

    def plan(self, reply: str, user_text: str = "") -> EmotionPlan:
        combined = f"{user_text} {reply}"
        emotion = Emotion.NEUTRAL
        for pattern, candidate in _RULES:
            if pattern.search(combined):
                emotion = candidate
                break
        mapping = EMOTION_MAPPINGS[emotion]
        intensity = 0.5 if emotion is Emotion.NEUTRAL else 0.65
        return EmotionPlan(
            reply=reply,
            emotion=emotion,
            emotion_intensity=intensity,
            voice_style=mapping["voice_style"],
            expression=mapping["expression"],
            micro_action=mapping["micro_action"],
        )

    def liveact_prompt(self, plan: EmotionPlan) -> str:
        """映射为 LiveAct 表情/小幅动作提示（作为 Worker 的 prompt 输入）。"""
        return (
            f"A young woman with {plan.expression.replace('_', ' ')}, "
            f"subtle {plan.micro_action.replace('_', ' ')}, natural lip sync, stable identity."
        )
