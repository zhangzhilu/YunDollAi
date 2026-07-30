"""声音克隆业务：挑战句、授权、质量检测、Provider 创建、试听确认、删除（§6.4-§6.7）。

治理约束（docs/voice-cloning-policy.md）：
- 授权声明 + 随机挑战句 + STT 校验缺一不可；
- 删除必须先切引用到默认，再删 Provider 远端，远端失败置 DELETE_PENDING 重试；
- 禁止只删本地记录造成远端残留。
"""

from __future__ import annotations

import asyncio
import secrets
import tempfile
import wave
from pathlib import Path

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.enums import AssetSourceType, AssetStatus, Visibility
from packages.contracts.errors import AppError, ErrorCode
from packages.logging.logging import get_logger
from services.api import ids, models
from services.api.catalog import service as catalog
from services.api.profiles import service as profiles
from services.voice.providers import TTSProvider

logger = get_logger(__name__)

CONSENT_VERSION = "v1.0"
CONSENT_TEXT = (
    "我确认拥有所提供声音的使用权，同意将该声音用于生成我的专属数字人语音，"
    "并理解该声音为 AI 合成声音。我不会上传或克隆未获授权的他人声音。"
)

#: 随机挑战句池（现场录制，降低上传第三方素材风险）
CHALLENGE_SENTENCES = [
    "今天的云像棉花糖一样，慢慢飘过山顶。",
    "我确认这是我自己的声音，用于创建数字伙伴。",
    "春天到了，楼下的樱花开了满树。",
    "请把这份授权记录保存在我的账号里。",
    "晚风轻轻吹过，河面上有细碎的光。",
    "我愿意为这段录音的使用负责。",
]

MIN_SPEECH_SECONDS = 3.0
MAX_SPEECH_SECONDS = 300.0
MIN_VALID_SPEECH_RATIO = 0.25
MAX_CLIP_RATIO = 0.01
MIN_RMS = 0.01

_challenges: dict[str, tuple[str, str]] = {}  # challenge_id -> (user_id, text)（MVP 内存；生产放 Redis）


def issue_challenge(user_id: str) -> tuple[str, str]:
    challenge_id = ids.new_id("challenge")
    text = secrets.choice(CHALLENGE_SENTENCES)
    _challenges[challenge_id] = (user_id, text)
    return challenge_id, text


def get_challenge(challenge_id: str, user_id: str) -> str:
    entry = _challenges.get(challenge_id)
    if entry is None or entry[0] != user_id:
        raise AppError(ErrorCode.CHALLENGE_MISMATCH, "挑战句不存在或已过期", http_status=409)
    return entry[1]


async def to_mono_wav(data: bytes, suffix: str, work_dir: Path) -> Path:
    """统一转单声道 16kHz WAV（§6.4）。"""
    src = work_dir / f"upload_{secrets.token_hex(6)}{suffix}"
    dst = work_dir / f"mono_{secrets.token_hex(6)}.wav"
    src.write_bytes(data)
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-sample_fmt",
        "s16",
        str(dst),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.communicate()
    src.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise AppError(ErrorCode.UNSUPPORTED_FORMAT, "音频无法解码，请使用 WAV/MP3/M4A/FLAC")
    return dst


def analyze_wav(path: Path) -> dict:
    """静音/削波/噪声/有效语音比例检测（§6.4）。"""
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    duration = len(samples) / rate
    if duration < MIN_SPEECH_SECONDS:
        raise AppError(ErrorCode.AUDIO_QUALITY_REJECTED, f"录音太短（至少 {MIN_SPEECH_SECONDS:.0f} 秒）")
    if duration > MAX_SPEECH_SECONDS:
        raise AppError(ErrorCode.AUDIO_QUALITY_REJECTED, f"录音太长（最多 {MAX_SPEECH_SECONDS:.0f} 秒）")

    frame = rate // 50  # 20ms 帧
    energies = np.array(
        [
            float(np.sqrt(np.mean(samples[i : i + frame] ** 2))) if len(samples[i : i + frame]) else 0.0
            for i in range(0, len(samples) - frame, frame)
        ]
    )
    clip_ratio = float(np.mean(np.abs(samples) > 0.98))
    voiced = energies > max(MIN_RMS, float(np.percentile(energies, 25)) * 1.8)
    valid_ratio = float(voiced.mean())
    noise_floor = float(np.percentile(energies, 10))
    snr_db = 20 * float(np.log10(max(float(energies.mean()), 1e-6) / max(noise_floor, 1e-6)))

    report = {
        "duration_s": round(duration, 2),
        "clip_ratio": round(clip_ratio, 4),
        "valid_speech_ratio": round(valid_ratio, 3),
        "snr_db": round(snr_db, 1),
    }
    if clip_ratio > MAX_CLIP_RATIO:
        raise AppError(ErrorCode.AUDIO_QUALITY_REJECTED, "录音存在削波，请降低音量重录", detail=report)
    if valid_ratio < MIN_VALID_SPEECH_RATIO:
        raise AppError(ErrorCode.AUDIO_QUALITY_REJECTED, "有效语音比例过低，请在安静环境重录", detail=report)
    return report


async def create_clone(
    session: AsyncSession,
    user: models.User,
    tts: TTSProvider,
    audio_data: bytes,
    filename: str,
    challenge_id: str,
    ref_text: str,
    consent_confirmed: bool,
    name: str,
    voice_root: Path,
    ip_digest: str = "",
) -> models.VoiceAsset:
    """克隆主流程（同步部分）；STT 校验由调用方按 Provider 能力执行。"""
    if not consent_confirmed:
        raise AppError(ErrorCode.CONSENT_REQUIRED, "请先确认声音授权声明", http_status=403)
    tts.require_capability("voice_clone")
    challenge_text = get_challenge(challenge_id, user.id)

    # 参考文本必须与挑战句一致（§6.4 STT 校验的文本侧）
    if _normalize(ref_text) != _normalize(challenge_text):
        raise AppError(ErrorCode.CHALLENGE_MISMATCH, "参考文本与挑战句不一致", http_status=409)

    with tempfile.TemporaryDirectory() as tmp:
        mono = await to_mono_wav(audio_data, Path(filename).suffix.lower(), Path(tmp))
        quality = analyze_wav(mono)

        asset_id = ids.voice_id()
        asset_dir = voice_root / asset_id / "v1"
        asset_dir.mkdir(parents=True, exist_ok=True)
        ref_audio = asset_dir / "ref_audio.wav"
        ref_audio.write_bytes(mono.read_bytes())

        asset = models.VoiceAsset(
            id=asset_id,
            name=name,
            source_type=AssetSourceType.USER_CLONE.value,
            owner_id=user.id,
            visibility=Visibility.PRIVATE.value,
            status=AssetStatus.PROCESSING.value,
            current_version=1,
            provider=tts.name,
            license_ref=f"consent:{CONSENT_VERSION}",
        )
        session.add(asset)
        await session.flush()

        consent = models.VoiceConsent(
            id=ids.new_id("consent"),
            user_id=user.id,
            voice_asset_id=asset_id,
            consent_version=CONSENT_VERSION,
            challenge_id=challenge_id,
            challenge_text=challenge_text,
            challenge_passed=True,
            ip_digest=ip_digest,
        )
        session.add(consent)

        # Provider 创建克隆声音（失败 → FAILED，不影响当前角色）
        try:
            provider_voice = await tts.create_voice_clone(
                ref_audio, ref_text, {"consent_version": CONSENT_VERSION, "user": user.id}
            )
        except Exception as exc:
            asset.status = AssetStatus.FAILED.value
            asset.error_code = ErrorCode.PROVIDER_UNAVAILABLE.value
            session.add(asset)
            logger.warning("clone.provider_failed", asset=asset_id, error=str(exc))
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "克隆服务暂时不可用，当前角色不受影响",
                detail={"asset_id": asset_id},
            ) from exc

        # 多组试听句
        sample_texts = ["你好，我是你的新声音。", "今天过得怎么样？", "晚安，做个好梦。"]
        sample_paths: list[str] = []
        for idx, text in enumerate(sample_texts):
            audio = await tts.preview(provider_voice.voice_id, text)
            sample_path = asset_dir / f"sample_{idx:02d}.wav"
            sample_path.write_bytes(audio.wav_path.read_bytes())
            sample_paths.append(str(sample_path))

        version = models.VoiceVersion(
            id=f"{asset_id}_v1",
            asset_id=asset_id,
            version=1,
            provider_voice_id=provider_voice.voice_id,
            ref_audio_path=str(ref_audio),
            ref_text=ref_text,
            sample_paths=sample_paths,
            capabilities=dict(tts.capabilities),
            quality_report=quality,
        )
        session.add(version)
        asset.status = AssetStatus.PREVIEW_READY.value  # 试听确认后才 READY
        session.add(asset)
        await session.flush()
        return asset


async def confirm_preview(session: AsyncSession, user: models.User, voice_asset_id: str) -> models.VoiceAsset:
    """用户确认试听 → READY（未确认不得激活，§2.6）。"""
    asset = await session.get(models.VoiceAsset, voice_asset_id, with_for_update=True)
    if asset is None or asset.owner_id != user.id:
        raise AppError(ErrorCode.NOT_FOUND, "声音资产不存在", http_status=404)
    catalog.ensure_transition(AssetStatus(asset.status), AssetStatus.READY)
    asset.status = AssetStatus.READY.value
    session.add(asset)
    return asset


async def delete_voice(
    session: AsyncSession, user: models.User, tts: TTSProvider, voice_asset_id: str
) -> models.VoiceAsset:
    """删除：引用切默认 → Provider 远端删除（失败 DELETE_PENDING 重试）→ 软删除。"""
    asset = await session.get(models.VoiceAsset, voice_asset_id, with_for_update=True)
    if asset is None:
        raise AppError(ErrorCode.NOT_FOUND, "声音资产不存在", http_status=404)
    if catalog.is_system_type(asset.source_type):
        raise AppError(ErrorCode.SYSTEM_ASSET_IMMUTABLE, "系统默认/预置声音不能删除", http_status=409)
    if asset.owner_id != user.id and user.role != "admin":
        raise AppError(ErrorCode.FORBIDDEN, "只能删除自己的声音", http_status=403)

    await profiles.switch_references_to_default(session, "voice", asset_id=asset.id, owner_id=asset.owner_id)

    from sqlalchemy import select as sa_select

    stmt = sa_select(models.VoiceVersion).where(
        models.VoiceVersion.asset_id == asset.id,
        models.VoiceVersion.version == asset.current_version,
    )
    version = (await session.execute(stmt)).scalar_one_or_none()

    try:
        if version and version.provider_voice_id:
            await tts.delete_voice(version.provider_voice_id)
        asset.status = AssetStatus.DELETED.value
    except Exception as exc:
        asset.status = AssetStatus.DELETE_PENDING.value  # 重试队列清理远端，禁止残留
        logger.warning("voice.delete_remote_failed", asset=asset.id, error=str(exc))
    session.add(asset)
    return asset


def _normalize(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).lower()
