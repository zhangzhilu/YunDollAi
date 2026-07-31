"""Qwen3-ASR 本地 STT 微服务（独立 yundoll-speech 环境运行）。

把 Qwen3-ASR-1.7B 封装成 OpenAI 兼容的 Whisper API 合同，
供主程序的 RemoteSTTProvider（services/speech/stt.py）调用：

  POST /v1/audio/transcriptions  multipart: file=WAV(或裸16kHz int16 PCM), language=zh-CN
                                 → {"text": "..."}
  GET  /v1/models                健康检查（与 RemoteTTSProvider.health 同一约定）

启动（yundoll-speech 环境）：
  python services/speech/qwen_asr_server.py
环境变量：QWEN_ASR_MODEL_PATH（默认 data/models/Qwen3-ASR-1.7B）、ASR_HOST、ASR_PORT
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np
import soundfile as sf
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile

MODEL_PATH = os.environ.get(
    "QWEN_ASR_MODEL_PATH",
    str(Path(__file__).resolve().parents[2] / "data" / "models" / "Qwen3-ASR-1.7B"),
)
HOST = os.environ.get("ASR_HOST", "127.0.0.1")
PORT = int(os.environ.get("ASR_PORT", "10096"))

LANGUAGE_MAP = {"zh-CN": "Chinese", "zh": "Chinese", "en": "English", "en-US": "English"}

app = FastAPI(title="qwen3-asr-stt")
_model = None


def get_model():
    """延迟加载：import qwen_asr 依赖 torch，进程启动时一次性就绪。"""
    global _model
    if _model is None:
        import torch
        from qwen_asr import Qwen3ASRModel

        _model = Qwen3ASRModel.from_pretrained(
            MODEL_PATH,
            dtype=torch.bfloat16,
            device_map="cuda:0",
            max_inference_batch_size=4,
            max_new_tokens=256,
        )
    return _model


def decode_audio(buf: bytes) -> tuple[np.ndarray, int]:
    """优先按 WAV 解析；失败则按裸 16kHz int16 单声道 PCM 处理。"""
    if buf[:4] == b"RIFF":
        data, sr = sf.read(io.BytesIO(buf), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data, sr
    pcm = np.frombuffer(buf, dtype=np.int16)
    if pcm.size == 0:
        raise HTTPException(status_code=400, detail="空音频")
    return pcm.astype(np.float32) / 32768.0, 16000


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": "qwen3-asr-1.7b", "object": "model"}]}


@app.post("/v1/audio/transcriptions")
def transcribe(file: UploadFile = File(...), language: str = Form(default="")) -> dict:
    buf = file.file.read()
    audio, sr = decode_audio(buf)
    result = get_model().transcribe(
        audio=(audio, sr),
        language=LANGUAGE_MAP.get(language),
    )
    return {"text": result[0].text if result else ""}


if __name__ == "__main__":
    get_model()  # 启动即加载，避免首请求长时间阻塞
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
