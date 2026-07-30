"""Avatar Orchestrator：会话快照、状态机、GPU 锁、取消、任务生命周期（§3.2、§7、§10）。

核心不变量：
1. 所有异步结果发送前校验 generation_id == session.active_generation_id（§10.4）；
2. 同一份 TTS WAV 驱动 LiveAct 并作为最终播放音频（§9.1）；
3. TTS 音频绝不提前发送给浏览器（§9.1）；
4. 单 GPU 单活跃生成任务（Worker 锁）。
"""

from services.orchestrator.manager import OrchestratorManager, SessionRuntime

__all__ = ["OrchestratorManager", "SessionRuntime"]
