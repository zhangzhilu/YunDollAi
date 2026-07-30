"""Seed 运行器：从 seeds/default_assets.yaml 幂等导入系统默认资产（§2.3、阶段2 门禁）。

幂等规则：
- 资产不存在 → 创建 READY + PUBLIC 资产与版本 1；
- 资产已存在且文件哈希未变 → 跳过；
- 文件变化 → 递增版本并重新校验（绝不在原版本上原地改文件）；
- system_defaults 单行 upsert 在事务内完成，保证默认唯一。
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import yaml
from sqlalchemy import select

from packages.asset_manifest.manifest import AssetManifest, build_manifest_files, load_manifest, sha256_file
from packages.config.settings import get_settings
from packages.database.engine import create_all, init_engine, session_scope
from packages.logging.logging import get_logger, setup_logging
from services.api import models

logger = get_logger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[3]


def ensure_manifest(package_dir: Path, asset_id: str, kind: str, source_type: str) -> AssetManifest:
    """manifest.yaml 缺失时自动生成（开发资产）；存在则加载并核验哈希。"""
    manifest_path = package_dir / "manifest.yaml"
    if not manifest_path.exists():
        files = build_manifest_files(package_dir)
        manifest_path.write_text(
            yaml.safe_dump(
                {
                    "asset_id": asset_id,
                    "kind": kind,
                    "source_type": source_type,
                    "version": 1,
                    "license_ref": "synthetic-dev-placeholder",
                    "source_desc": "scripts/generate_dev_assets.py 程序化合成，正式演示前必须替换",
                    "files": files,
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
    manifest = load_manifest(manifest_path)
    errors = manifest.verify()
    if errors:
        raise SystemExit(f"manifest 校验失败 {manifest_path}: {[f'{e.path}:{e.reason}' for e in errors]}")
    return manifest


def copy_to_system_root(package_dir: Path, asset_id: str, version: int, settings) -> Path:
    """把发布包复制到 SYSTEM_ASSET_ROOT/{kind}s/{asset_id}/{version}/。"""
    target = Path(settings.system_asset_root) / f"{asset_id}" / f"v{version}"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(package_dir, target)
    return target


async def seed_appearance(session, entry: dict, settings) -> tuple[bool, str]:
    asset_id = entry["asset_id"]
    package_dir = REPO_ROOT / entry["package_dir"]
    manifest = ensure_manifest(package_dir, asset_id, "appearance", entry["source_type"])

    asset = await session.get(models.AppearanceAsset, asset_id, with_for_update=True)
    existing_hashes = None
    if asset is not None:
        stmt = select(models.AppearanceVersion).where(
            models.AppearanceVersion.asset_id == asset_id,
            models.AppearanceVersion.version == asset.current_version,
        )
        current = (await session.execute(stmt)).scalar_one_or_none()
        existing_hashes = current.file_hashes if current else None

    if asset is not None and existing_hashes == manifest.files:
        return False, f"{asset_id} 无变化，跳过"

    version = 1 if asset is None else asset.current_version + 1
    root = copy_to_system_root(package_dir, asset_id, version, settings)

    version_row = models.AppearanceVersion(
        id=f"{asset_id}_v{version}",
        asset_id=asset_id,
        version=version,
        root_path=str(root),
        source_image_path=str(root / "source.jpg"),
        normalized_416x720=str(root / "normalized" / "portrait_416x720.png"),
        normalized_512x512=str(root / "normalized" / "portrait_512x512.png"),
        thumbnail_path=str(root / "thumbnail.webp"),
        state_media={
            state: [str(p) for p in sorted((root / "states" / state).glob("*.mp4"))]
            for state in ("idle", "listening", "acknowledging", "error_fallback")
        },
        preview_path=str(root / "preview" / "speaking_preview.mp4"),
        file_hashes=manifest.files,
        liveact_model_version="synthetic-dev",
    )
    session.add(version_row)

    if asset is None:
        asset = models.AppearanceAsset(
            id=asset_id,
            name=entry["name"],
            source_type=entry["source_type"],
            owner_id=None,
            visibility="PUBLIC",
            status="READY",
            is_default=bool(entry.get("is_default")),
            current_version=version,
            license_ref=manifest.license_ref,
        )
    else:
        asset.current_version = version
        asset.status = "READY"
        asset.name = entry["name"]
    session.add(asset)
    return True, f"{asset_id} → v{version} READY"


async def seed_voice(session, entry: dict, settings) -> tuple[bool, str]:
    asset_id = entry["asset_id"]
    package_dir = REPO_ROOT / entry["package_dir"]

    asset = await session.get(models.VoiceAsset, asset_id, with_for_update=True)
    sample_hashes = {f: sha256_file(package_dir / f) for f in entry.get("sample_files", [])}
    if asset is not None:
        stmt = select(models.VoiceVersion).where(
            models.VoiceVersion.asset_id == asset_id,
            models.VoiceVersion.version == asset.current_version,
        )
        current = (await session.execute(stmt)).scalar_one_or_none()
        if current and current.quality_report.get("sample_hashes") == sample_hashes:
            return False, f"{asset_id} 无变化，跳过"

    version = 1 if asset is None else asset.current_version + 1
    target = Path(settings.system_asset_root) / asset_id / f"v{version}"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    sample_paths: list[str] = []
    for name in entry.get("sample_files", []):
        shutil.copy2(package_dir / name, target / name)
        sample_paths.append(str(target / name))

    version_row = models.VoiceVersion(
        id=f"{asset_id}_v{version}",
        asset_id=asset_id,
        version=version,
        provider_voice_id=entry["provider_voice_id"],
        sample_paths=sample_paths,
        capabilities={"preset": True, "voice_clone": False, "voice_design": False, "streaming": False},
        quality_report={"sample_hashes": sample_hashes, "note": "synthetic dev placeholder"},
    )
    session.add(version_row)

    if asset is None:
        asset = models.VoiceAsset(
            id=asset_id,
            name=entry["name"],
            source_type=entry["source_type"],
            owner_id=None,
            visibility="PUBLIC",
            status="READY",
            is_default=bool(entry.get("is_default")),
            current_version=version,
            provider=entry["provider"],
            language=entry.get("language", "zh-CN"),
            tags=list(entry.get("tags", [])),
            license_ref="synthetic-dev-placeholder",
        )
    else:
        asset.current_version = version
        asset.status = "READY"
        asset.name = entry["name"]
    session.add(asset)
    return True, f"{asset_id} → v{version} READY"


async def run(seed_file: Path | None = None) -> None:
    settings = get_settings()
    init_engine(settings.database_url)
    await create_all()

    seed_path = seed_file or REPO_ROOT / "seeds" / "default_assets.yaml"
    config = yaml.safe_load(seed_path.read_text(encoding="utf-8"))

    async with session_scope() as session:
        for entry in config.get("appearances", []):
            changed, msg = await seed_appearance(session, entry, settings)
            logger.info("seed.appearance", changed=changed, msg=msg)
        for entry in config.get("voices", []):
            changed, msg = await seed_voice(session, entry, settings)
            logger.info("seed.voice", changed=changed, msg=msg)

        # system_defaults 单行 upsert（事务内保证默认唯一）
        defaults = await session.get(models.SystemDefaults, 1, with_for_update=True)
        default_appearance = next(e["asset_id"] for e in config["appearances"] if e.get("is_default"))
        default_voice = next(e["asset_id"] for e in config["voices"] if e.get("is_default"))
        fallback_voice = next((e["asset_id"] for e in config["voices"] if e.get("is_fallback")), None)
        if defaults is None:
            defaults = models.SystemDefaults(
                id=1,
                default_appearance_id=default_appearance,
                default_voice_id=default_voice,
                fallback_voice_id=fallback_voice,
                default_profile_config={
                    "display_name": "小芸",
                    "user_nickname": "你",
                    "language": "zh-CN",
                    "reply_style": "gentle",
                },
            )
        else:
            defaults.default_appearance_id = default_appearance
            defaults.default_voice_id = default_voice
            defaults.fallback_voice_id = fallback_voice
        session.add(defaults)

        # 默认标记与 system_defaults 对齐（防止两个/没有默认）
        appearance_rows = (await session.execute(select(models.AppearanceAsset))).scalars().all()
        for row in appearance_rows:
            row.is_default = row.id == default_appearance
            session.add(row)
        voice_rows = (await session.execute(select(models.VoiceAsset))).scalars().all()
        for row in voice_rows:
            row.is_default = row.id == default_voice
            session.add(row)

    logger.info("seed.done", seed_file=str(seed_path))
    print("Seed 完成（幂等，可重复执行）")


if __name__ == "__main__":
    setup_logging()
    seed_arg = Path(sys.argv[sys.argv.index("--extra") + 1]) if "--extra" in sys.argv else None
    asyncio.run(run(seed_arg))
