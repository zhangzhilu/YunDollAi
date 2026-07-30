"""资产/媒体文件 URL 映射与静态挂载。

开发模式直接挂载；生产应在 Caddy 前加会话签名校验（docs/deployment.md §4-§5）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from packages.config.settings import get_settings


def mount_file_servers(app: FastAPI) -> None:
    settings = get_settings()
    for mount, root in (
        ("/assets/system", settings.system_asset_root),
        ("/assets/appearances", settings.appearance_root),
        ("/assets/voices", settings.voice_root),
    ):
        path = Path(root)
        path.mkdir(parents=True, exist_ok=True)
        app.mount(mount, StaticFiles(directory=str(path)), name=f"files:{mount}")


def url_for_path(file_path: str | None) -> str | None:
    """把磁盘路径转换为可访问 URL；无法映射返回 None。"""
    if not file_path:
        return None
    settings = get_settings()
    path = Path(file_path)
    for prefix, root in (
        ("/media", settings.media_root),
        ("/assets/system", settings.system_asset_root),
        ("/assets/appearances", settings.appearance_root),
        ("/assets/voices", settings.voice_root),
    ):
        try:
            rel = path.relative_to(Path(root))
            return f"{prefix}/{rel.as_posix()}"
        except ValueError:
            continue
    return None
