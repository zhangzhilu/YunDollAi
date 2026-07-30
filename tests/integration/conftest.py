"""集成测试专用夹具：每个测试结束释放全局引擎（避免跨事件循环复用）。"""

from __future__ import annotations

import pytest_asyncio


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine_per_test():
    yield
    from packages.database.engine import dispose_engine

    await dispose_engine()
