"""情绪规划器单元测试（§7.5 固定情绪集合）。"""

from packages.contracts.enums import Emotion
from services.speech.emotion import EMOTION_MAPPINGS, EmotionPlanner


def test_concerned_for_tired_user() -> None:
    plan = EmotionPlanner().plan("听起来你今天真的很累。", "我今天有点累")
    assert plan.emotion is Emotion.CONCERNED
    assert plan.voice_style == "soft"
    assert plan.micro_action == "slight_head_tilt"


def test_happy_for_good_news() -> None:
    plan = EmotionPlanner().plan("真的吗？太好了！", "我今天特别开心")
    assert plan.emotion is Emotion.HAPPY


def test_neutral_default() -> None:
    plan = EmotionPlanner().plan("今天星期二。", "")
    assert plan.emotion is Emotion.NEUTRAL
    assert 0.0 <= plan.emotion_intensity <= 1.0


def test_all_emotions_have_mappings() -> None:
    for emotion in Emotion:
        mapping = EMOTION_MAPPINGS[emotion]
        assert {"voice_style", "expression", "micro_action"} <= set(mapping)


def test_liveact_prompt_contains_expression() -> None:
    planner = EmotionPlanner()
    plan = planner.plan("听起来你今天真的很累。", "累")
    prompt = planner.liveact_prompt(plan)
    assert "gentle concern" in prompt
    assert "lip sync" in prompt
