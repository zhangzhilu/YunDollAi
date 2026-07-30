"""pytest 共享夹具：临时数据目录、测试配置、ASGI 客户端、已 Seed 的数据库。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def test_data_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("yundoll_data")


@pytest.fixture(scope="session")
def test_settings_env(test_data_dir: Path) -> Path:
    """把全部数据路径指向临时目录，使用 mock Provider。"""
    env = {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{test_data_dir}/app.db",
        "MEDIA_ROOT": str(test_data_dir / "media"),
        "APPEARANCE_ROOT": str(test_data_dir / "appearances"),
        "VOICE_ROOT": str(test_data_dir / "voices"),
        "SYSTEM_ASSET_ROOT": str(test_data_dir / "system_assets"),
        "TTS_PROVIDER": "mock",
        "LLM_PROVIDER": "mock",
        "STT_PROVIDER": "mock",
        "LIVEACT_MOCK": "true",
        "SECRET_KEY": "test_secret_key_at_least_32_bytes_long!!",
        "JWT_SECRET": "test_jwt_secret_at_least_32_bytes_long!",
    }
    for key, value in env.items():
        os.environ[key] = value
    return test_data_dir


@pytest_asyncio.fixture
async def seeded(test_settings_env: Path) -> Path:
    """空库建表 + 生成合成默认资产 + 幂等 Seed（每测试一次，幂等保证快速）。"""
    from packages.config.settings import get_settings
    from packages.database.engine import dispose_engine

    get_settings.cache_clear()
    await dispose_engine()

    # 生成合成默认资产（幂等：已存在则跳过）
    appearances_pkg = REPO_ROOT / "seeds" / "assets" / "appearances" / "default_01"
    if not (appearances_pkg / "normalized" / "portrait_416x720.png").exists():
        subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "generate_dev_assets.py")],
            check=True,
            capture_output=True,
        )

    from services.api.seed.run import run as seed_run

    await seed_run()
    return test_settings_env


@pytest_asyncio.fixture
async def client(seeded: Path):
    """已 Seed 环境下的 ASGI 测试客户端（每个测试独立事件循环与引擎）。"""
    from packages.config.settings import get_settings
    from packages.database.engine import dispose_engine
    from services.api.main import create_app

    get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    await dispose_engine()


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    """注册并登录测试用户（每次唯一用户名），返回认证头。"""
    import uuid

    username = f"user_{uuid.uuid4().hex[:8]}"
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "testpass123"},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def admin_headers(client: AsyncClient, auth_headers: dict) -> dict[str, str]:
    """把当前用户提升为 admin（测试直接改库），返回原认证头。"""
    import jwt as pyjwt
    from sqlalchemy import select

    from packages.config.settings import get_settings
    from packages.database.engine import session_scope
    from services.api import models

    token = auth_headers["Authorization"].removeprefix("Bearer ")
    user_id = pyjwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])["sub"]
    async with session_scope() as session:
        user = (await session.execute(select(models.User).where(models.User.id == user_id))).scalar_one()
        user.role = "admin"
        session.add(user)
    return auth_headers


@pytest.fixture
def clean_data_dir(test_settings_env: Path) -> Path:
    """需要全新空库的测试：先清空再重建。"""
    yield test_settings_env
    shutil.rmtree(test_settings_env, ignore_errors=True)
