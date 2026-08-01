"""FunASR Paraformer STT 微服务（独立 conda env `yundoll-funasr`，CPU 推理）。

把 FunASR `paraformer-zh`（ModelScope 仓库 `damo/paraformer-zh`）封装成 OpenAI 兼容的
`/v1/audio/transcriptions` 接口，供主程序的 `RemoteSTTProvider`
（services/speech/stt.py，跨实现）调用；取代旧 `qwen_asr_server.py`
（Qwen3-ASR；保留 30 天回退窗口，期间通过 .env 中 ASR_PROVIDER 切回）。

启动（yundoll-funasr 环境）：
    python services/speech/funasr_server.py
环境变量：
    ASR_HOST / ASR_PORT        默认 127.0.0.1 / 10095
    FUNASR_MODEL               默认 "paraformer-zh"
    FUNASR_MODEL_REVISION      默认 "v2.0.4"
    FUNASR_MODEL_CACHE         默认 modelscope hub cache 路径；
                               提前用 modelscope.snapshot_download 拉到本地可减少首次启动延迟
    ASR_LANGUAGE_HINT          默认 zh-CN（仅作日志；FunASR Paraformer 中文模型无需参数）

性能：CPU 推理（Torch CPU），单条 ≤10s 音频 ≈200-500ms（i9-14900K 量级；仓库实例
CPU 36C/72T，应 ≤300ms；首条含 ONNX/numpy warm-up 略慢）。不并发：每请求串行处理，
足够 ASR 链路（人讲话几十毫秒间隔）。
"""

from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile

HOST = os.environ.get("ASR_HOST", "127.0.0.1")
PORT = int(os.environ.get("ASR_PORT", "10095"))
MODEL_NAME = os.environ.get("FUNASR_MODEL", "paraformer-zh")
MODEL_REVISION = os.environ.get("FUNASR_MODEL_REVISION", "v2.0.4")
LANGUAGE_HINT = os.environ.get("ASR_LANGUAGE_HINT", "zh-CN")

app = FastAPI(title="funasr-paraformer-stt")
_model = None
_lock_count = 0  # 简易并发观测


def get_model():
    """延迟加载（只在启动首次访问时 import funasr）。"""
    global _model
    if _model is None:
        from funasr import AutoModel  # 重量级，进程级单例
        _model = AutoModel(
            model=MODEL_NAME,
            model_revision=MODEL_REVISION,
            disable_update=True,  # 内网/隔离环境不联网升级
        )
    return _model


def decode_audio(buf: bytes) -> tuple[np.ndarray, int]:
    """WAV 优先；失败按 16kHz int16 单声道裸 PCM 处理（与上游 PCM 上行兼容）。"""
    if buf[:4] == b"RIFF":
        data, sr = sf.read(io.BytesIO(buf), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data, sr
    pcm = np.frombuffer(buf, dtype=np.int16)
    if pcm.size == 0:
        raise HTTPException(status_code=400, detail="空音频")
    return pcm.astype(np.float32) / 32768.0, 16000


@app.get("/health")
def health() -> dict:
    """启动即加载模型；返回 ready；加载中返回 loading。"""
    if _model is None:
        return {"status": "loading", "model": MODEL_NAME, "revision": MODEL_REVISION}
    return {"status": "ready", "model": MODEL_NAME, "revision": MODEL_REVISION}


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": MODEL_NAME, "object": "model"}]}


@app.post("/v1/audio/transcriptions")
def transcribe(file: UploadFile = File(...), language: str = Form(default="")) -> dict:
    """OpenAI Whisper 兼容合同；返回 {"text": "..."}。"""
    global _lock_count
    _lock_count += 1
    try:
        buf = file.file.read()
        audio, sr = decode_audio(buf)

        # FunASR 需要文件路径而非 ndarray；写到 /tmp
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            sf.write(tmp.name, audio, sr, subtype="PCM_16")
            tmp_path = tmp.name

        try:
            result = get_model().generate(input=tmp_path)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        text = ""
        if isinstance(result, list) and result:
            item = result[0]
            if isinstance(item, dict):
                text = item.get("text", "")
        return {"text": text, "language": language or LANGUAGE_HINT}
    finally:
        _lock_count -= 1


if __name__ == "__main__":
    # 启动即预加载：避免首请求花 30s 装载
    get_model()
    print(f"[funasr-server] started on http://{HOST}:{PORT} model={MODEL_NAME}@{MODEL_REVISION}", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
