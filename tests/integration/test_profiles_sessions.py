"""角色选择与会话快照测试（§2.8、AGENTS.md 必须测试 6-8、11）。"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def _second_ready_assets(client: AsyncClient, admin_headers: dict) -> tuple[str, str]:
    """造出第二套 READY 的人物与声音（复制默认资产的文件，每次唯一 ID）。"""
    import uuid

    from sqlalchemy import select

    from packages.database.engine import session_scope
    from services.api import models

    suffix = uuid.uuid4().hex[:8]
    appearance_id = f"appearance_preset_{suffix}"
    voice_id = f"voice_preset_{suffix}"

    async with session_scope() as session:
        stmt = select(models.AppearanceVersion).where(
            models.AppearanceVersion.asset_id == "appearance_default_01"
        )
        app_v = (await session.execute(stmt)).scalar_one()
        appearance = models.AppearanceAsset(
            id=appearance_id,
            name="预置人物02",
            source_type="SYSTEM_PRESET",
            visibility="PUBLIC",
            status="READY",
            current_version=1,
            license_ref="synthetic-dev-placeholder",
        )
        session.add(appearance)
        session.add(
            models.AppearanceVersion(
                id=f"{appearance_id}_v1",
                asset_id=appearance_id,
                version=1,
                root_path=app_v.root_path,
                normalized_416x720=app_v.normalized_416x720,
                normalized_512x512=app_v.normalized_512x512,
                thumbnail_path=app_v.thumbnail_path,
                state_media=dict(app_v.state_media),
                preview_path=app_v.preview_path,
                file_hashes=dict(app_v.file_hashes),
            )
        )
        stmt = select(models.VoiceVersion).where(models.VoiceVersion.asset_id == "voice_default_01")
        voice_v = (await session.execute(stmt)).scalar_one()
        voice = models.VoiceAsset(
            id=voice_id,
            name="预置声音02",
            source_type="SYSTEM_PRESET",
            visibility="PUBLIC",
            status="READY",
            current_version=1,
            provider="mock",
            license_ref="synthetic-dev-placeholder",
        )
        session.add(voice)
        session.add(
            models.VoiceVersion(
                id=f"{voice_id}_v1",
                asset_id=voice_id,
                version=1,
                provider_voice_id="mock_voice_fallback_01",
                sample_paths=list(voice_v.sample_paths),
                capabilities=dict(voice_v.capabilities),
            )
        )
    return appearance_id, voice_id


async def test_atomic_selection_success(client: AsyncClient, auth_headers: dict) -> None:
    appearance_id, voice_id = await _second_ready_assets(client, auth_headers)
    resp = await client.put(
        "/api/v1/me/character-profile/selection",
        headers=auth_headers,
        json={"appearance_asset_id": appearance_id, "voice_asset_id": voice_id, "apply_mode": "NOW"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["applied"] == "NOW"
    assert data["profile"]["appearance_asset_id"] == appearance_id
    assert data["profile"]["voice_asset_id"] == voice_id


async def test_atomic_selection_rolls_back_on_one_failure(client: AsyncClient, auth_headers: dict) -> None:
    """人物/声音任一项未就绪 → 整体回滚，原配置不变。"""
    before = (await client.get("/api/v1/me/character-profile", headers=auth_headers)).json()

    # 未就绪声音：用户自己的 PRIVATE + PROVISIONING 资产（可见但未 READY）
    import uuid

    import jwt as pyjwt

    from packages.config.settings import get_settings
    from packages.database.engine import session_scope
    from services.api import models

    token = auth_headers["Authorization"].removeprefix("Bearer ")
    user_id = pyjwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])["sub"]
    draft_id = f"voice_provisioning_{uuid.uuid4().hex[:8]}"
    async with session_scope() as session:
        session.add(
            models.VoiceAsset(
                id=draft_id,
                name="处理中声音",
                source_type="USER_CLONE",
                visibility="PRIVATE",
                status="PROVISIONING",
                current_version=1,
                provider="mock",
                owner_id=user_id,
            )
        )

    resp = await client.put(
        "/api/v1/me/character-profile/selection",
        headers=auth_headers,
        json={
            "appearance_asset_id": "appearance_default_01",
            "voice_asset_id": draft_id,
            "apply_mode": "NOW",
        },
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "ASSET_NOT_READY"

    after = (await client.get("/api/v1/me/character-profile", headers=auth_headers)).json()
    assert after["appearance_asset_id"] == before["appearance_asset_id"]
    assert after["voice_asset_id"] == before["voice_asset_id"]


async def test_active_session_writes_pending(client: AsyncClient, auth_headers: dict) -> None:
    """活跃会话中修改配置写 pending_profile，下一会话应用（§2.8）。"""
    appearance_id, voice_id = await _second_ready_assets(client, auth_headers)

    # 创建活跃会话
    sess = await client.post("/api/v1/sessions", headers=auth_headers)
    assert sess.status_code == 201, sess.text
    session_id = sess.json()["session_id"]
    old_snapshot = sess.json()["snapshot"]

    resp = await client.put(
        "/api/v1/me/character-profile/selection",
        headers=auth_headers,
        json={"appearance_asset_id": appearance_id, "voice_asset_id": voice_id, "apply_mode": "NEXT_SESSION"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["applied"] == "NEXT_SESSION"
    assert data["profile"]["pending_profile"]["appearance_asset_id"] == appearance_id
    # 当前配置不变
    assert data["profile"]["appearance_asset_id"] != appearance_id

    # 会话快照仍锁定旧资产（当前会话不换脸换声）
    detail = await client.get(f"/api/v1/sessions/{session_id}", headers=auth_headers)
    assert detail.json()["snapshot"]["appearance_asset_id"] == old_snapshot["appearance_asset_id"]

    # 结束会话 → 新会话自动应用 pending
    await client.delete(f"/api/v1/sessions/{session_id}", headers=auth_headers)
    sess2 = await client.post("/api/v1/sessions", headers=auth_headers)
    assert sess2.status_code == 201
    assert sess2.json()["snapshot"]["appearance_asset_id"] == appearance_id
    assert sess2.json()["snapshot"]["voice_asset_id"] == voice_id


async def test_snapshot_immutable_to_admin_unpublish(client: AsyncClient, admin_headers: dict) -> None:
    """管理员下架不影响已开始会话的快照（§2.8）。"""
    appearance_id, voice_id = await _second_ready_assets(client, admin_headers)
    await client.put(
        "/api/v1/me/character-profile/selection",
        headers=admin_headers,
        json={"appearance_asset_id": appearance_id, "voice_asset_id": voice_id, "apply_mode": "NOW"},
    )
    sess = await client.post("/api/v1/sessions", headers=admin_headers)
    session_id = sess.json()["session_id"]

    # 管理员下架该预置人物
    resp = await client.post(f"/api/v1/admin/appearances/{appearance_id}/unpublish", headers=admin_headers)
    assert resp.status_code == 200

    detail = await client.get(f"/api/v1/sessions/{session_id}", headers=admin_headers)
    assert detail.json()["snapshot"]["appearance_asset_id"] == appearance_id  # 快照不变

    # 普通用户不可再选择已下架资产（不可见 → 403）
    import uuid

    resp = await client.post(
        "/api/v1/auth/register", json={"username": f"plain_{uuid.uuid4().hex[:8]}", "password": "password123"}
    )
    plain_headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    resp = await client.put(
        "/api/v1/me/character-profile/selection",
        headers=plain_headers,
        json={"appearance_asset_id": appearance_id, "voice_asset_id": voice_id, "apply_mode": "NOW"},
    )
    assert resp.status_code == 403  # UNPUBLISHED 对普通用户不可见


async def test_single_active_session_limit(client: AsyncClient, auth_headers: dict) -> None:
    """第一版限制单活跃会话（§13.5）。"""
    sess = await client.post("/api/v1/sessions", headers=auth_headers)
    assert sess.status_code == 201
    again = await client.post("/api/v1/sessions", headers=auth_headers)
    assert again.status_code == 409
    await client.delete(f"/api/v1/sessions/{sess.json()['session_id']}", headers=auth_headers)
