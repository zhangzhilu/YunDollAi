"""资产发布包 manifest 的加载、校验与哈希核验（§5.2、docs/asset-authoring.md）。

Seed 与发布门禁共用：文件缺失或 sha256 不匹配即失败，绝不允许带病 READY。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REQUIRED_MANIFEST_FIELDS = ("asset_id", "kind", "source_type", "version", "license_ref", "files")


@dataclass
class ManifestError:
    path: str
    reason: str


@dataclass
class AssetManifest:
    asset_id: str
    kind: str
    source_type: str
    version: int
    license_ref: str
    source_desc: str = ""
    preview_text: str = "你好，我是你的数字伙伴。"
    files: dict[str, str] = field(default_factory=dict)
    root: Path | None = None

    def verify(self) -> list[ManifestError]:
        """核验 manifest 声明的全部文件存在且哈希匹配。"""
        errors: list[ManifestError] = []
        assert self.root is not None
        for rel, expected_sha in self.files.items():
            path = self.root / rel
            if not path.is_file():
                errors.append(ManifestError(rel, "文件缺失"))
                continue
            actual = sha256_file(path)
            if expected_sha and actual != expected_sha:
                errors.append(
                    ManifestError(rel, f"sha256 不匹配: 期望 {expected_sha[:12]}… 实际 {actual[:12]}…")
                )
        return errors


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(manifest_path: Path) -> AssetManifest:
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    missing = [f for f in REQUIRED_MANIFEST_FIELDS if f not in raw]
    if missing:
        raise ValueError(f"manifest 缺少必填字段 {missing}: {manifest_path}")
    return AssetManifest(
        asset_id=raw["asset_id"],
        kind=raw["kind"],
        source_type=raw["source_type"],
        version=int(raw["version"]),
        license_ref=raw["license_ref"],
        source_desc=raw.get("source_desc", ""),
        preview_text=raw.get("preview_text", "你好，我是你的数字伙伴。"),
        files=dict(raw["files"]),
        root=manifest_path.parent,
    )


def build_manifest_files(root: Path, patterns: tuple[str, ...] = ("**/*",)) -> dict[str, str]:
    """为目录生成 files 映射（制作发布包时使用）。"""
    files: dict[str, str] = {}
    for pattern in patterns:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and path.name != "manifest.yaml":
                files[str(path.relative_to(root))] = sha256_file(path)
    return files
