"""短句分段器单元测试（门禁：§7.4 策略）。"""

from services.speech.segmenter import SentenceSegmenter


def feed_all(seg: SentenceSegmenter, text: str) -> list[str]:
    out: list[str] = []
    for ch in text:
        out.extend(seg.push(ch))
    out.extend(seg.flush())
    return out


def test_first_segment_short_and_natural() -> None:
    seg = SentenceSegmenter()
    out = feed_all(seg, "听起来你今天真的很累。要不要先坐下来喝口水？我在这儿陪着你。")
    assert out[0] == "听起来你今天真的很累。"
    assert 4 <= len(out[0]) <= 13  # 第一段 4-12 个中文字符 + 标点
    assert len(out) == 3


def test_later_segments_respect_max_length() -> None:
    seg = SentenceSegmenter()
    long_text = "今天天气很好，" + "我们一起出去走走吧，" * 6 + "你觉得呢？"
    out = feed_all(seg, long_text)
    assert all(len(s) <= 35 for s in out[1:]), out
    assert "".join(out).replace("，", "").replace("。", "") == long_text.replace("，", "").replace("。", "")


def test_flush_forces_remainder_out() -> None:
    seg = SentenceSegmenter()
    assert seg.push("你好") == []
    assert seg.flush() == ["你好"]


def test_hard_limit_cuts_at_last_break() -> None:
    seg = SentenceSegmenter(first_min=4, first_max=12, later_min=10, later_max=30)
    out = feed_all(seg, "我今天特别特别开心，因为项目终于上线了，而且一次通过所有验收，大家都松了一口气。")
    assert all(len(s) <= 31 for s in out)
    assert "".join(out) == "我今天特别特别开心，因为项目终于上线了，而且一次通过所有验收，大家都松了一口气。"


def test_no_mechanical_first_sentence() -> None:
    """禁止机械首句：第一段必须来自真实回复内容。"""
    seg = SentenceSegmenter()
    out = feed_all(seg, "我在听，你继续说。")
    assert out[0] == "我在听，你继续说。" or out[0].startswith("我在听")


def test_english_and_digits_do_not_break() -> None:
    seg = SentenceSegmenter()
    out = feed_all(seg, "GPT-5 发布了。性能提升很明显！")
    assert out == ["GPT-5 发布了。", "性能提升很明显！"]
