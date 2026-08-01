"""check_system 合同测试：DEBUG 面板状态区依赖的键必须齐全且取值合理。"""

from __future__ import annotations

from services.api.health.checks import check_system


async def test_check_system_keys_and_ranges() -> None:
    snap = await check_system()

    assert snap["cpu_count"] > 0

    mem = snap["mem"]
    assert mem["total_gb"] > 0
    assert 0 <= mem["used_gb"] <= mem["total_gb"]
    assert 0 <= mem["pct"] <= 100

    disk = snap["disk"]
    assert disk["total_gb"] > 0
    assert 0 <= disk["pct"] <= 100

    assert isinstance(snap["gpus"], list)


async def test_check_system_gpu_shape_when_present() -> None:
    snap = await check_system()
    # 无卡环境 gpus 留空合法；有卡时字段形状必须与前端 SystemSnapshot 一致
    for gpu in snap["gpus"]:
        assert isinstance(gpu["name"], str) and gpu["name"]
        assert gpu["mem_total_mib"] > 0
        assert 0 <= gpu["mem_used_mib"] <= gpu["mem_total_mib"]
        assert 0 <= gpu["mem_pct"] <= 100
