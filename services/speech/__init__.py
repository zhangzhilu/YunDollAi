"""语音流水线：VAD → STT → 流式 LLM → 短句分段 → 情绪规划（《数字人女友项目V1.0》§7）。

实时只发生在用户输入、字幕、理解和任务编排；LiveAct 回答为短句准实时生成。
"""

from services.speech.emotion import EmotionPlanner
from services.speech.segmenter import SentenceSegmenter

__all__ = ["EmotionPlanner", "SentenceSegmenter"]
