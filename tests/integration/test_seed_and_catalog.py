"""阶段2 门禁测试：空库 Seed、幂等、默认唯一性、健康检查（AGENTS.md 阶段2）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def test_seed_makes_defaults_ready(client: AsyncClient) -> None:
    """空数据库 Seed 后默认人物/声音 READY，健康检查通过。"""
    resp = await client.get("/api/v1/health/default-assets")
    assert resp.status_code == 200
    data = resp.json()
    assert data["appearance"]["status"] == "ready", data
    assert data["voice"]["status"] == "ready", data

    health = (await client.get("/api/v1/health")).json()
    assert health["default_appearance"] == "ready"
    assert health["default_voice"] == "ready"


async def test_seed_is_idempotent(seeded: Path) -> None:
    """重复执行 Seed 幂等：版本不递增，默认仍唯一。"""
    from sqlalchemy import func, select

    from packages.database.engine import session_scope
    from services.api import models
    from services.api.seed.run import run as seed_run

    await seed_run()
    async with session_scope() as session:
        versions = (
            await session.execute(
                select(func.count(models.AppearanceVersion.id)).where(
                    models.AppearanceVersion.asset_id == "appearance_default_01"
                )
            )
        ).scalar_one()
        assert versions == 1, f"幂等 Seed 不应递增版本，当前 {versions}"

        defaults_count = (
            await session.execute(
                select(func.count(models.AppearanceAsset.id)).where(
                    models.AppearanceAsset.is_default.is_(True)
                )
            )
        ).scalar_one()
        assert defaults_count == 1, "系统默认人物必须唯一"

        voice_defaults = (
            await session.execute(
                select(func.count(models.VoiceAsset.id)).where(models.VoiceAsset.is_default.is_(True))
            )
        ).scalar_one()
        assert voice_defaults == 1, "系统默认声音必须唯一"


async def test_health_fails_when_default_file_missing(seeded: Path, test_settings_env: Path) -> None:
    """默认文件缺失时健康检查必须失败（AGENTS.md 约束 9）。"""
    from sqlalchemy import select

    from packages.database.engine import session_scope
    from services.api import models
    from services.api.health.checks import check_default_appearance

    async with session_scope() as session:
        stmt = select(models.AppearanceVersion).where(
            models.AppearanceVersion.asset_id == "appearance_default_01"
        )
        version = (await session.execute(stmt)).scalar_one()
        missing = Path(version.normalized_416x720)
        backup = missing.with_suffix(".bak")
        missing.rename(backup)
        try:
            result = await check_default_appearance(session)
        finally:
            backup.rename(missing)
    assert result["status"] == "not_ready"
    assert any("文件缺失" in p for p in result["problems"])


async def test_first_login_auto_binds_default_profile(client: AsyncClient) -> None:
    """首次注册/登录自动绑定默认角色，无需任何设置（§2.3）。"""
    resp = await client.post("/api/v1/auth/register", json={"username": "newbie", "password": "password123"})
    assert resp.status_code == 201
    token = resp.json()["access_token"]

    profile = await client.get("/api/v1/me/character-profile", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    data = profile.json()
    assert data["appearance_asset_id"] == "appearance_default_01"
    assert data["voice_asset_id"] == "voice_default_01"


async def test_catalog_visibility(client: AsyncClient, auth_headers: dict) -> None:
    """目录只展示系统 READY+PUBLISHED 与本人资产。"""
    resp = await client.get("/api/v1/catalog/appearances?scope=system", headers=auth_headers)
    assert resp.status_code == 200
    assets = resp.json()
    assert all(a["status"] == "READY" for a in assets)
    assert any(a["is_default"] for a in assets)

    voices = (await client.get("/api/v1/catalog/voices?scope=system", headers=auth_headers)).json()
    assert any(v["is_default"] for v in voices)

    defaults = (await client.get("/api/v1/catalog/defaults", headers=auth_headers)).json()
    assert defaults["appearance"]["appearance_asset_id"] == "appearance_default_01"
    assert defaults["fallback_voice"]["voice_asset_id"] == "voice_fallback_01"
