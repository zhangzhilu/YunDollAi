"""Qwen3-TTS 本地 TTS 微服务（独立 yundoll-speech 环境运行）。

把 Qwen3-TTS-12Hz-1.7B-CustomVoice 封装成 OpenAI 兼容合同，
供主程序的 RemoteTTSProvider（services/voice/providers.py）调用：

  POST /v1/audio/speech  JSON {"model","voice","input","response_format":"wav"} → WAV 字节
  GET  /v1/models        健康检查（RemoteTTSProvider.health 调用）
  GET  /v1/audio/voices  列出模型内置音色（调试/目录用）

voice 字段直接映射 Qwen3-TTS 内置 speaker（Serena/Vivian/...）；
系统默认声 voice_default_01 等目录名由 seed 层映射到 speaker，见 DEFAULT_SPEAKER。
情感控制（instruct）待后续阶段扩展协议。

启动（yundoll-speech 环境）：
  python services/voice/qwen_tts_server.py
环境变量：QWEN_TTS_MODEL_PATH（默认 data/models/Qwen3-TTS-12Hz-1.7B-CustomVoice）、
          QWEN_TTS_DEFAULT_SPEAKER（默认 Serena）、TTS_HOST、TTS_PORT
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import soundfile as sf
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

MODEL_PATH = os.environ.get(
    "QWEN_TTS_MODEL_PATH",
    str(Path(__file__).resolve().parents[2] / "data" / "models" / "Qwen3-TTS-12Hz-1.7B-CustomVoice"),
)
# 双卡共存：TTS 钉 GPU1，GPU0 留给 ASR（LiveAct 双卡 SP 占满两卡各 ~25GB，见阶段5 定稿）
CUDA_DEVICE = os.environ.get("QWEN_TTS_CUDA_DEVICE", "cuda:0")
HOST = os.environ.get("TTS_HOST", "127.0.0.1")
PORT = int(os.environ.get("TTS_PORT", "10097"))
DEFAULT_SPEAKER = os.environ.get("QWEN_TTS_DEFAULT_SPEAKER", "Serena")  # 温柔年轻女声，贴合小芸人设

app = FastAPI(title="qwen3-tts")
_model = None


def get_model():
    """延迟加载：import qwen_tts 依赖 torch，进程启动时一次性就绪。"""
    global _model
    if _model is None:
        import torch
        from qwen_tts import Qwen3TTSModel

        _model = Qwen3TTSModel.from_pretrained(
            MODEL_PATH,
            dtype=torch.bfloat16,
            device_map=CUDA_DEVICE,
        )
    return _model


class SpeechRequest(BaseModel):
    model: str = ""
    voice: str = ""
    input: str
    response_format: str = "wav"


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": "qwen3-tts-12hz-1.7b-customvoice", "object": "model"}]}


@app.get("/v1/audio/voices")
def voices() -> dict:
    speakers = sorted(get_model().get_supported_speakers())
    return {"voices": speakers, "default": DEFAULT_SPEAKER}


@app.post("/v1/audio/speech")
def speech(req: SpeechRequest) -> Response:
    text = req.input.strip()
    if not text:
        raise HTTPException(status_code=400, detail="空文本")
    model = get_model()
    # get_supported_speakers() 返回小写名；大小写不敏感匹配回 canonical 名，未知音色回退默认
    canonical = {s.lower(): s for s in model.get_supported_speakers()}
    speaker = canonical.get((req.voice or "").lower(), DEFAULT_SPEAKER)
    wavs, sr = model.generate_custom_voice(text=text, language="Chinese", speaker=speaker)
    buf = io.BytesIO()
    sf.write(buf, wavs[0], sr, format="WAV")
    return Response(content=buf.getvalue(), media_type="audio/wav")


if __name__ == "__main__":
    get_model()  # 启动即加载，避免首请求长时间阻塞
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
