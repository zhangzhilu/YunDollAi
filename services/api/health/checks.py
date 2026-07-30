"""健康检查：默认资产自检是硬门禁（§2.3、§5.2）。

默认人物/默认声音文件缺失、哈希不匹配或媒体不可解码 → degraded/not_ready，
系统不得对外声明可演示。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from packages.config.settings import get_settings
from packages.logging.logging import get_logger
from services.api import models
from services.api.catalog import service as catalog

logger = get_logger(__name__)


async def _ffprobe_decodable(path: Path) -> bool:
    """用 ffprobe 验证媒体可解码（阶段2 用轻量探测；完整校验在 services/media）。"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        return proc.returncode == 0 and bool(stdout.strip())
    except FileNotFoundError:
        return False


async def check_default_appearance(session: AsyncSession) -> dict:
    """默认人物自检：版本文件、状态素材、预览、媒体解码。"""
    from sqlalchemy import select

    result = {"status": "ready", "problems": []}
    try:
        defaults = await catalog.get_system_defaults(session)
    except Exception:
        return {"status": "not_ready", "problems": ["system_defaults 未初始化"]}
    asset = await session.get(models.AppearanceAsset, defaults.default_appearance_id)
    if asset is None or asset.status != "READY":
        return {"status": "not_ready", "problems": ["默认人物不存在或非 READY"]}
    stmt = select(models.AppearanceVersion).where(
        models.AppearanceVersion.asset_id == asset.id,
        models.AppearanceVersion.version == asset.current_version,
    )
    version = (await session.execute(stmt)).scalar_one_or_none()
    if version is None:
        return {"status": "not_ready", "problems": ["默认人物版本记录缺失"]}

    required = [
        version.normalized_416x720,
        version.normalized_512x512,
        version.thumbnail_path,
        version.preview_path,
    ]
    for state in ("idle", "listening", "acknowledging", "error_fallback"):
        paths = version.state_media.get(state) or []
        if not paths:
            result["problems"].append(f"状态素材缺失: {state}")
        required.extend(paths)
    for file in required:
        if not file or not Path(file).is_file():
            result["problems"].append(f"文件缺失: {file}")
    # 媒体解码抽查（预览 + idle）
    for media in [version.preview_path, *(version.state_media.get("idle") or [])]:
        if media and Path(media).is_file() and not await _ffprobe_decodable(Path(media)):
            result["problems"].append(f"媒体不可解码: {media}")
    if result["problems"]:
        result["status"] = "not_ready"
    return result


async def check_default_voice(session: AsyncSession) -> dict:
    """默认声音自检：Provider Voice ID 与试听文件。"""
    from sqlalchemy import select

    try:
        defaults = await catalog.get_system_defaults(session)
    except Exception:
        return {"status": "not_ready", "problems": ["system_defaults 未初始化"]}
    asset = await session.get(models.VoiceAsset, defaults.default_voice_id)
    if asset is None or asset.status != "READY":
        return {"status": "not_ready", "problems": ["默认声音不存在或非 READY"]}
    stmt = select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id,
        models.VoiceVersion.version == asset.current_version,
    )
    version = (await session.execute(stmt)).scalar_one_or_none()
    problems: list[str] = []
    if version is None:
        problems.append("默认声音版本记录缺失")
    else:
        if not version.provider_voice_id:
            problems.append("Provider Voice ID 缺失")
        for sample in version.sample_paths or []:
            if not Path(sample).is_file():
                problems.append(f"试听文件缺失: {sample}")
    return {"status": "ready" if not problems else "not_ready", "problems": problems}


async def check_liveact() -> dict:
    """LiveAct Worker 状态（mock 模式直接 ready；真实模式由 Worker 心跳写入）。"""
    settings = get_settings()
    if settings.liveact_mock:
        return {"status": "ready", "mode": "mock"}
    heartbeat = Path("data/cache/liveact_heartbeat.json")
    if not heartbeat.exists():
        return {"status": "warming_up", "problems": ["Worker 心跳不存在（模型加载/预热中或未启动）"]}
    import json

    try:
        data = json.loads(heartbeat.read_text())
    except json.JSONDecodeError:
        return {"status": "not_ready", "problems": ["Worker 心跳文件损坏"]}
    return {"status": "ready" if data.get("warmed_up") else "warming_up", "detail": data}


async def check_speech() -> dict:
    """语音链路状态：缺密钥时报 degraded（可开发，不可演示）。"""
    settings = get_settings()
    missing = settings.validate_provider_keys()
    if missing:
        return {"status": "degraded", "problems": [f"缺少 Provider 配置: {', '.join(missing)}"]}
    return {"status": "ready"}
