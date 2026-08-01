"""SoulX-FlashHead Lite Worker 封装（§8，2026-08-01 主路径）。

- 模型常驻、预热后 ready；单 GPU0 单活跃任务（GPU 锁）。
- POST 到 `services/flashhead_worker/server.py`（127.0.0.1:10099）；mock 模式仅用于
  无 GPU 环境的链路测试，禁止冒充真实生成。
- 与旧 `services/liveact_worker/` 是不同进程、不同端口；旧版保留作 30 天对照基准。
"""

from services.flashhead_worker.worker import (
    FlashHeadJob,
    FlashHeadResult,
    FlashHeadWorker,
    create_worker,
)

__all__ = ["FlashHeadJob", "FlashHeadResult", "FlashHeadWorker", "create_worker"]
