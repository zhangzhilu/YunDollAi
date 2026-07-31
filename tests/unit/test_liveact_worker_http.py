"""LiveActWorker 真实模式（HTTP 客户端）合同测试：拦截 httpx.AsyncClient。

覆盖：预热轮询 / 预热失败 / 生成成功映射 / 409 GPU_BUSY / 取消语义 /
假成功防御（服务端报 success 但文件缺失）/ FP4 Feature Flag 门禁。
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest

from packages.config.settings import Settings
from packages.contracts.errors import AppError
from services.liveact_worker.worker import LiveActJob, LiveActWorker


class _FakeResponse:
    def __init__(self, status_code: int = 200, body: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body or {}
        self.text = text

    def json(self) -> dict:
        return self._body


class _FakeClient:
    """按 URL 路由的假 httpx.AsyncClient；health_states 依序返回后钉在末值。"""

    health_states: ClassVar[list[str]] = ["ready"]
    generate_response: ClassVar[_FakeResponse] = _FakeResponse(200, {"status": "success"})
    posts: ClassVar[list[dict]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc) -> None:
        pass

    async def get(self, url: str) -> _FakeResponse:
        state = (
            _FakeClient.health_states.pop(0)
            if len(_FakeClient.health_states) > 1
            else _FakeClient.health_states[0]
        )
        return _FakeResponse(200, {"status": state})

    async def post(self, url: str, json: dict) -> _FakeResponse:
        _FakeClient.posts.append({"url": url, "json": json})
        if url.endswith("/cancel"):
            return _FakeResponse(200, {"cancelled": json["job_id"]})
        return _FakeClient.generate_response


@pytest.fixture
def fake_http(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    _FakeClient.health_states = ["ready"]
    _FakeClient.posts = []
    return _FakeClient


@pytest.fixture
def settings() -> Settings:
    return Settings(
        liveact_mock=False,
        liveact_server_url="http://127.0.0.1:10098",
        liveact_warmup_poll_seconds=0.01,
        liveact_warmup_timeout_seconds=5,
    )


@pytest.fixture
def job(tmp_path: Path) -> LiveActJob:
    return LiveActJob(
        reference_image=tmp_path / "ref.png",
        tts_wav=tmp_path / "seg.wav",
        prompt="微笑说话",
        session_id="s1",
        turn_id="t1",
        generation_id="g1",
        out_dir=tmp_path,
    )


@pytest.mark.asyncio
async def test_warmup_polls_until_ready(fake_http, settings: Settings) -> None:
    fake_http.health_states = ["loading", "warming", "ready"]
    worker = LiveActWorker(settings)
    await worker.warmup()  # 不抛异常即通过
    assert worker._warmed_up


@pytest.mark.asyncio
async def test_warmup_server_error_fails_fast(fake_http, settings: Settings) -> None:
    fake_http.health_states = ["error"]
    worker = LiveActWorker(settings)
    with pytest.raises(AppError) as exc_info:
        await worker.warmup()
    assert exc_info.value.http_status == 503


@pytest.mark.asyncio
async def test_generate_success_maps_video(fake_http, settings: Settings, job: LiveActJob) -> None:
    video = job.out_dir / "g1_no_audio.mp4"
    video.write_bytes(b"fake-mp4")
    fake_http.generate_response = _FakeResponse(
        200,
        {"status": "success", "video_path": str(video), "metrics": {"liveact_ms": 1234.0, "mode": "real"}},
    )
    worker = LiveActWorker(settings)
    await worker.warmup()
    result = await worker.generate(job)
    assert result.status == "success"
    assert result.video_no_audio == video
    assert result.metrics["liveact_ms"] == 1234.0
    assert result.metrics["mode"] == "real"
    # 载荷合同：job 字段完整上送
    sent = fake_http.posts[0]["json"]
    assert sent["job_id"] == "g1"
    assert sent["image"].endswith("ref.png")
    assert sent["audio"].endswith("seg.wav")


@pytest.mark.asyncio
async def test_generate_409_gpu_busy(fake_http, settings: Settings, job: LiveActJob) -> None:
    fake_http.generate_response = _FakeResponse(409, text="GPU_BUSY")
    worker = LiveActWorker(settings)
    await worker.warmup()
    result = await worker.generate(job)
    assert result.status == "failed"
    assert result.error_code == "GPU_BUSY"


@pytest.mark.asyncio
async def test_generate_cancelled_maps_error_code(fake_http, settings: Settings, job: LiveActJob) -> None:
    fake_http.generate_response = _FakeResponse(200, {"status": "cancelled"})
    worker = LiveActWorker(settings)
    await worker.warmup()
    result = await worker.generate(job)
    assert result.status == "cancelled"
    assert result.error_code == "GENERATION_CANCELLED"


@pytest.mark.asyncio
async def test_generate_fake_success_without_file_is_failed(
    fake_http, settings: Settings, job: LiveActJob
) -> None:
    """服务端报 success 但产物缺失 → 必须判失败（禁止假成功，AGENTS 明确禁止）。"""
    fake_http.generate_response = _FakeResponse(
        200, {"status": "success", "video_path": str(job.out_dir / "ghost.mp4"), "metrics": {}}
    )
    worker = LiveActWorker(settings)
    await worker.warmup()
    result = await worker.generate(job)
    assert result.status == "failed"
    assert result.error_code == "LIVEACT_FAILED"


@pytest.mark.asyncio
async def test_request_cancel_posts_to_server(fake_http, settings: Settings, job: LiveActJob) -> None:
    import asyncio

    worker = LiveActWorker(settings)
    await worker.warmup()
    worker._cancel_flags["g1"] = asyncio.Event()
    worker.request_cancel("g1")
    await asyncio.sleep(0.05)  # 让 fire-and-forget 任务跑完
    assert any(p["url"].endswith("/cancel") and p["json"]["job_id"] == "g1" for p in fake_http.posts)


@pytest.mark.asyncio
async def test_fp4_requires_feature_flag(settings: Settings, job: LiveActJob) -> None:
    settings = settings.model_copy(update={"liveact_precision": "fp4", "liveact_fp4_experimental": False})
    worker = LiveActWorker(settings)
    worker._warmed_up = True
    with pytest.raises(AppError) as exc_info:
        await worker.generate(job)
    assert exc_info.value.http_status == 409
