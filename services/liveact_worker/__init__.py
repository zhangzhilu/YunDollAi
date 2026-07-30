"""SoulX-LiveAct Worker 封装（§8）。

- 模型常驻、预热后 ready；单 GPU 单活跃任务（GPU 锁）；
- 每个视频块边界检查取消标志；超时与结构化错误；
- mock 模式：无 GPU 环境下生成格式合法的占位无声视频（明确标注），仅用于链路测试。
"""

from services.liveact_worker.worker import LiveActJob, LiveActResult, LiveActWorker, create_worker

__all__ = ["LiveActJob", "LiveActResult", "LiveActWorker", "create_worker"]
