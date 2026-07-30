"""自定义人物异步 Provisioning（§5.5）：状态素材 + 固定测试句说话预览。

处理期间用户继续使用当前/默认人物；任一步失败资产置 FAILED，
不影响当前角色；用户确认预览后才 READY。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy import select

from packages.config.settings import get_settings
from packages.contracts.enums import AssetStatus
from packages.database.engine import session_scope
from packages.logging.logging import get_logger
from services.api import models
from services.media.mux import mux_response
from services.media.validate import MediaValidationError, validate_media

logger = get_logger(__name__)

PREVIEW_TEXT = "你好，我是你的数字伙伴，很高兴见到你。"
STATE_KINDS = ("idle", "listening", "acknowledging", "error_fallback")


async def _render_state_loop(image: Path, out: Path, zoom_amount: float) -> None:
    """由标准化照片生成 2s 状态循环（mock 模式：轻微呼吸缩放；真实模式由 LiveAct 生成）。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-t",
        "2",
        "-i",
        str(image),
        "-vf",
        f"scale=416:720,zoompan=z='1+{zoom_amount:.3f}*sin(2*PI*on/48)':d=48:"
        "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=416x720:fps=24,format=yuv420p",
        "-c:v",
        "libx264",
        "-an",
        str(out),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"状态素材生成失败 {out}: {stderr.decode()[-200:]}")


async def provision_appearance(asset_id: str) -> None:
    """后台任务：生成状态素材与说话预览，做媒体校验，写进度。"""
    settings = get_settings()
    async with session_scope() as session:
        asset = await session.get(models.AppearanceAsset, asset_id, with_for_update=True)
        if asset is None:
            return
        stmt = select(models.AppearanceVersion).where(
            models.AppearanceVersion.asset_id == asset_id,
            models.AppearanceVersion.version == asset.current_version,
        )
        version = (await session.execute(stmt)).scalar_one()
        asset.status = AssetStatus.PROVISIONING.value
        asset.progress = 10
        session.add(asset)

    try:
        root = Path(version.root_path)
        image = Path(version.normalized_416x720)

        # 状态素材（4 种）
        state_media: dict[str, list[str]] = {}
        for idx, state in enumerate(STATE_KINDS):
            out = root / "states" / state / "loop_01.mp4"
            await _render_state_loop(image, out, zoom_amount=0.01 + idx * 0.005)
            state_media[state] = [str(out)]
            await _update_progress(asset_id, 20 + idx * 15)

        # 固定测试句说话预览：mock TTS + 嘴型缩放视频 + 合成 + 校验
        from services.voice.providers import synth_tone_wav

        preview_dir = root / "preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        tts_wav = preview_dir / "preview_tts.wav"
        synth_tone_wav(tts_wav, PREVIEW_TEXT, base_hz=520.0)
        no_audio = preview_dir / "speaking_no_audio.mp4"
        await _render_state_loop(image, no_audio, zoom_amount=0.03)
        preview_mp4 = preview_dir / "speaking_preview.mp4"
        await mux_response(no_audio, tts_wav, preview_mp4)
        try:
            await validate_media(preview_mp4, expected_fps=float(settings.liveact_fps))
        except MediaValidationError as exc:
            raise RuntimeError(f"预览媒体校验失败: {exc.report.errors}") from exc

        async with session_scope() as session:
            asset = await session.get(models.AppearanceAsset, asset_id, with_for_update=True)
            stmt = select(models.AppearanceVersion).where(
                models.AppearanceVersion.asset_id == asset_id,
                models.AppearanceVersion.version == asset.current_version,
            )
            version = (await session.execute(stmt)).scalar_one()
            version.state_media = state_media
            version.preview_path = str(preview_mp4)
            asset.status = AssetStatus.PREVIEW_READY.value
            asset.progress = 100
            asset.error_code = None
            session.add_all([asset, version])
        logger.info("provision.done", asset=asset_id)
    except Exception as exc:
        logger.exception("provision.failed", asset=asset_id, error=str(exc))
        async with session_scope() as session:
            asset = await session.get(models.AppearanceAsset, asset_id, with_for_update=True)
            if asset is not None:
                asset.status = AssetStatus.FAILED.value
                asset.error_code = "PREVIEW_GENERATION_FAILED"
                asset.progress = None
                session.add(asset)


async def _update_progress(asset_id: str, progress: int) -> None:
    async with session_scope() as session:
        asset = await session.get(models.AppearanceAsset, asset_id, with_for_update=True)
        if asset is not None:
            asset.progress = progress
            session.add(asset)
