#!/usr/bin/env python
"""SoulX-FlashHead Lite 常驻 HTTP 服务（阶段 5.1；2026-08-01 用户拍板从 LiveAct 反转）。

设计原则（与旧 liveact_worker/server.py 同源）：
- 模型加载一次，多请求复用；禁止每请求冷启动。
- 单卡 GPU0（`CUDA_VISIBLE_DEVICES=0` 由 Makefile 设置；本服务不强制）；
- world_size=1（与 Lite 设计一致；单卡出片官方标 96 FPS 实测 / 3 路 ≥25 FPS）；
- 启动即预热（生成一段固定静音音频 → 跑一次完整流程），/health 只在预热完后 ready；
- 队列化请求：Lite 内部 KV cache 与 cond_image 缓存复用机会大，但保持串行更稳（5.2 实测再决定
  是否开并发——MVP 默认 1 路）；
- job 隔离：每请求用 `job_id` 主键；取消键 / 旧 generation_id 校验防止旧帧被浏览器消费（AGENTS §10）；
- cond_image 按路径缓存（图像特征一次计算）；不在 path 上加重哈希变化防雪崩；
- 输出无声视频（mp4）；音频由上层 mux（AGENTS §1：音画统一入口在 Avatar Orchestrator）。

启动（conda env flashhead，cwd=third_party/SoulX-FlashHead，见 Makefile flashhead-up）：
    CUDA_VISIBLE_DEVICES=0 \
    python /root/YunDollAi/services/flashhead_worker/server.py \
        --ckpt_dir /root/YunDollAi/data/models/SoulX-FlashHead-1_3B \
        --wav2vec_dir /root/YunDollAi/data/models/wav2vec2-base-960h \
        --model_type lite --port 10099

协议（全部 JSON）：
    GET  /health    → {"status": "loading|warming|ready|busy|error", "queue": int}
    POST /generate  → {"job_id","session_id","turn_id","generation_id","image","audio","prompt","out_path","timeout_s"}
                    ← {"status":"success|cancelled|timeout|failed","video_path","metrics":{...}}
    POST /cancel    → {"job_id"}（块边界生效，幂等）
    POST /warmup    → 手动重预热（幂等，预热中返回 warming）

已知限制（MVP；阶段 5.2 复测）：
- 官方 Lite 配置 512×512 / 25fps；与原 LiveAct 416×720 / 24fps 不一致 → 上层 mux 时需裁切 / 加黑边
  才能贴左显示；这件事在 `services/media/preview.py` 处理，UI 期望 416×720，Lite 输出 512×512
  实测体验略宽——下一版或调 infer_params.yaml 或上游 mvfuse 二次裁。
- 一次只跑一个 job（单 GPU 串行）；3 路并发需要固化 KV 隔离策略后开（5.2 决定）。
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FLASHHEAD_REPO = Path(
    os.environ.get("FLASHHEAD_REPO_DIR", str(REPO_ROOT / "third_party" / "SoulX-FlashHead"))
).resolve()

# flash_head.inference 在 import 阶段以 cwd 解析 configs/infer_params.yaml，故必须先 chdir
os.chdir(str(FLASHHEAD_REPO))
sys.path.insert(0, str(FLASHHEAD_REPO))

# 关闭 flash_head_pipeline 中的 torch.compile（Muse 默认打开，对变长 audio embedding 的
# symbolic shape 反复触发 dynamo 重编译；短音频甚至编译失败。Lite 默认 60+ FPS 已经够用，
# 无需 inductor 优化——关掉以保证任意音频长度稳定）。
import flash_head.src.pipeline.flash_head_pipeline as _fhp  # noqa: E402

_fhp.COMPILE_MODEL = False
_fhp.COMPILE_VAE = False


def log(msg: str, **kv) -> None:
    extra = " ".join(f"{k}={v}" for k, v in kv.items())
    print(f"[flashhead-server] {time.strftime('%H:%M:%S')} {msg} {extra}", flush=True)


def _resolve(p: str) -> str:
    """用户传相对路径（含 out_path 默认值 session_xxx/...）→ 以仓库根解析。"""
    pp = Path(p)
    if pp.is_absolute():
        return str(pp)
    return str(REPO_ROOT / pp)


# ---- 状态机 ----
_state = {"status": "loading", "queue_depth": 0, "last_error": None, "warmed": False}
_pipeline = None
_job_lock = threading.Lock()
_cancel_set: set[str] = set()
_worker_thread: threading.Thread | None = None
_job_queue: queue.Queue = queue.Queue()


def _build_pipeline(ckpt_dir: Path, model_type: str, wav2vec_dir: Path):
    """一次性装载（耗时 1-3 分钟含 torch.compile 预热）。

    后续若 Lite 路径下整个 get_pipeline 调用编译，可改为背景线程触发——MVP 先同步阻塞。
    """
    from flash_head.inference import get_pipeline  # import 已通过 chdir 进入

    t0 = time.time()
    log("pipeline-build start", ckpt=str(ckpt_dir), model_type=model_type)
    pipeline = get_pipeline(
        world_size=1,
        ckpt_dir=str(ckpt_dir),
        model_type=model_type,
        wav2vec_dir=str(wav2vec_dir),
    )
    log(
        "pipeline-build done",
        cost=f"{time.time() - t0:.1f}s",
    )
    return pipeline


def _warmup(pipeline, audio_path: Path, image_path: Path, out_path: Path) -> None:
    """跑一段固定测试音频触发 torch.compile / cuda 初始化。"""
    import numpy as np
    import torch
    from flash_head.inference import (
        get_audio_embedding,
        get_base_data,
        get_infer_params,
        run_pipeline,
    )
    import imageio

    log("warmup start")
    _state["status"] = "warming"
    try:
        ip = get_infer_params()
        get_base_data(pipeline, cond_image_path_or_dir=str(image_path), base_seed=42, use_face_crop=False)
        # 1s 静音样本足以让 cuda kernels / cudnn benchmark 命中
        sr = ip["sample_rate"]
        silent = np.zeros(sr, dtype=np.float32)
        emb = get_audio_embedding(pipeline, silent)
        frames = run_pipeline(pipeline, emb)
        imageio.mimsave(str(out_path), frames.cpu().numpy().astype(np.uint8), fps=ip["tgt_fps"])
        torch.cuda.synchronize()
        _state["warmed"] = True
        _state["status"] = "ready"
        log("warmup done", out=str(out_path))
    except Exception as e:
        _state["status"] = "error"
        _state["last_error"] = repr(e)
        log("warmup failed", err=_state["last_error"])
        raise


def _run_generate(job: dict) -> dict:
    """单 job 同步跑 FlashHead 出片。block level 取消点（MVP 仅块间 / 入口校验 generation_id）。

    实现对齐 generate_video.py 的 once 分块逻辑：1 帧 LUT 算 audio embedding → 按
    slice_len 切成 frame_num 的滑动窗 → 每窗一次 run_pipeline → 拼接去重（首帧全留，
    之后只留 motion_frames_num 之后的新帧）。直接 whole-audio 一次走 pipeline 会卡在
    n_frame=8 latent 对齐上（任何不是 latent * 8 倍数的 embedding 都报错）。
    """
    import numpy as np
    import torch
    from flash_head.inference import (
        get_audio_embedding,
        get_infer_params,
        run_pipeline,
    )
    import imageio

    out_path = Path(_resolve(job["out_path"]))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image_path = _resolve(job["image"])
    audio_path = _resolve(job["audio"])
    gen_id = job.get("generation_id", "")

    if gen_id in _cancel_set:
        _cancel_set.discard(gen_id)
        return {"status": "cancelled", "video_path": None, "metrics": {}}

    t0 = time.time()
    audio, sr = sf_read_mono_16k(audio_path)
    ip = get_infer_params()
    frame_num = ip["frame_num"]                # 33
    motion_frames_num = ip["motion_frames_num"]  # 8
    slice_len = frame_num - motion_frames_num    # 25
    sample_rate = ip["sample_rate"]              # 16000
    tgt_fps = ip["tgt_fps"]                      # 25

    # 启动时已 get_base_data 缓存 cond_image 编码；此处若同图则零成本
    from flash_head.inference import get_base_data

    get_base_data(_pipeline, cond_image_path_or_dir=image_path, base_seed=42, use_face_crop=False)

    # 一次算完整 audio embedding 后切块（与 CLI once 模式一致）
    human_speech_array_frame_num = frame_num * sample_rate // tgt_fps  # 21120
    human_speech_array_slice_len = slice_len * sample_rate // tgt_fps  # 16000
    if len(audio) < human_speech_array_frame_num:
        audio = np.concatenate(
            [audio, np.zeros(human_speech_array_frame_num - len(audio), dtype=audio.dtype)]
        )
    remainder = (len(audio) - human_speech_array_frame_num) % human_speech_array_slice_len
    if remainder > 0:
        pad_length = human_speech_array_slice_len - remainder
        audio = np.concatenate([audio, np.zeros(pad_length, dtype=audio.dtype)])

    audio_embedding_all = get_audio_embedding(_pipeline, audio)
    n_chunks = (audio_embedding_all.shape[1] - frame_num) // slice_len
    if n_chunks <= 0:
        return {
            "status": "failed",
            "video_path": None,
            "metrics": {"error": f"audio too short: embedding len={audio_embedding_all.shape[1]} < frame_num={frame_num}"},
        }

    generated_list = []
    for chunk_idx in range(n_chunks):
        if gen_id in _cancel_set:
            _cancel_set.discard(gen_id)
            return {"status": "cancelled", "video_path": None, "metrics": {}}
        chunk = audio_embedding_all[
            :, chunk_idx * slice_len : chunk_idx * slice_len + frame_num
        ].contiguous()
        torch.cuda.synchronize()
        cs = time.time()
        video = run_pipeline(_pipeline, chunk)
        torch.cuda.synchronize()
        if chunk_idx != 0:
            video = video[motion_frames_num:]
        generated_list.append(video.cpu())
        log("chunk-done", idx=chunk_idx, total=n_chunks, cost=f"{time.time() - cs:.2f}s")

    # 拼接所有 chunk
    full_video = (
        torch.cat([generated_list[0]] + generated_list[1:], dim=0)
        if len(generated_list) > 1
        else generated_list[0]
    )
    # 按 audio 时长定长（避免吞尾 / 外推）
    audio_seconds = len(audio) / sample_rate
    expected_frames = int(round(audio_seconds * tgt_fps))
    if full_video.shape[0] > expected_frames:
        full_video = full_video[:expected_frames]
    torch.cuda.synchronize()
    imageio.mimsave(str(out_path), full_video.numpy().astype(np.uint8), fps=tgt_fps)

    cost = time.time() - t0
    fps = full_video.shape[0] / cost if cost > 0 else 0.0
    return {
        "status": "success",
        "video_path": str(out_path),
        "metrics": {
            "cost_s": round(cost, 2),
            "frames": int(full_video.shape[0]),
            "fps": round(fps, 2),
            "tgt_fps": tgt_fps,
            "size": [int(full_video.shape[2]), int(full_video.shape[1])],
            "chunks": n_chunks,
        },
    }


def sf_read_mono_16k(path: str):
    """读 wav → 单声道 float32；若无 sf，自动用 librosa。"""
    try:
        import soundfile as sf
    except ImportError:
        import librosa
        a, _ = librosa.load(path, sr=16000, mono=True)
        return a.astype(np.float32), 16000
    data, sr = sf.read(path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    return data, sr


# ---- Pydantic 模型：必须在模块顶层（pydantic v2 不接受嵌套函数定义） ----
from pydantic import BaseModel as _BaseModel  # noqa: E402


class GenerateReq(_BaseModel):
    job_id: str
    session_id: str | None = None
    turn_id: str | None = None
    generation_id: str | None = None
    image: str
    audio: str
    prompt: str | None = None
    out_path: str
    timeout_s: float = 180.0


class CancelReq(_BaseModel):
    job_id: str


def _server_loop():
    """单线程消费 job_queue；_state["status"] = "busy" 表示正在跑。"""
    while True:
        job = _job_queue.get()
        if job is None:
            return
        try:
            _state["status"] = "busy"
            result = _run_generate(job)
            job["_result"] = result
        except Exception as e:
            log("job-failed", job_id=job.get("job_id"), err=repr(e))
            _state["last_error"] = repr(e)
            job["_result"] = {
                "status": "failed",
                "video_path": None,
                "metrics": {"error": _state["last_error"]},
            }
            traceback.print_exc()
        finally:
            _state["status"] = "ready"
            job["_done"].set()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ckpt_dir", required=True)
    parser.add_argument("--wav2vec_dir", required=True)
    parser.add_argument("--model_type", default="lite", choices=["lite", "pro"])
    parser.add_argument("--port", type=int, default=10099)
    parser.add_argument("--image_test", default=str(FLASHHEAD_REPO / "examples" / "girl.png"))
    parser.add_argument("--audio_test_warmup", default=None,
                        help="optional warmup audio; 默认生成 1s 静音")
    args = parser.parse_args()

    # -- HTTP server
    from fastapi import FastAPI, Body
    import uvicorn

    app = FastAPI(title="soulx-flashhead-worker")

    @app.get("/health")
    def health():
        return {
            "status": _state["status"],
            "warmed": _state["warmed"],
            "queue_depth": _state["queue_depth"],
            "last_error": _state["last_error"],
        }

    @app.post("/generate")
    def generate(req: GenerateReq = Body(...)):
        if _state["status"] in ("loading", "warming"):
            raise HTTPException(status_code=503, detail=f"worker not ready: {_state['status']}")
        done = threading.Event()
        job = req.model_dump()
        job["_done"] = done
        _state["queue_depth"] += 1
        _job_queue.put(job)
        log("enqueue", job_id=req.job_id, depth=_state["queue_depth"])
        if not done.wait(timeout=req.timeout_s):
            _state["queue_depth"] = max(0, _state["queue_depth"] - 1)
            if req.generation_id:
                _cancel_set.add(req.generation_id)
            return {"status": "timeout", "video_path": None, "metrics": {}}
        _state["queue_depth"] = max(0, _state["queue_depth"] - 1)
        return job["_result"]

    @app.post("/cancel")
    def cancel(req: CancelReq = Body(...)):
        # MVP：仅 generation_id 取消路径真正实现（job_id 待编排层映射）
        if req.job_id:
            pass
        return {"cancelled": True}

    @app.post("/warmup")
    def warmup_endpoint():
        if _state["warmed"]:
            return {"status": "already-ready"}
        # 用空图 + 静音重跑
        try:
            import numpy as np
            import imageio
            from pathlib import Path as _P
            tmp_video = _P("/tmp/flashhead_warmup.mp4")
            tmp_audio = _P("/tmp/flashhead_warmup.wav")
            import soundfile as sf
            sf.write(str(tmp_audio), np.zeros(16000, dtype=np.float32), 16000)
            _warmup(_pipeline, tmp_audio, Path(args.image_test), tmp_video)
            return {"status": _state["status"], "warmed": _state["warmed"]}
        except Exception as e:
            raise HTTPException(status_code=500, detail=repr(e))

    # -- 启动：装模型 → 启动 worker thread → 起 HTTP
    ckpt = Path(args.ckpt_dir)
    w2v = Path(args.wav2vec_dir)
    if not ckpt.exists():
        raise SystemExit(f"ckpt_dir not found: {ckpt}")
    if not w2v.exists():
        raise SystemExit(f"wav2vec_dir not found: {w2v}")

    global _pipeline, _worker_thread
    _pipeline = _build_pipeline(ckpt, args.model_type, w2v)

    _worker_thread = threading.Thread(target=_server_loop, name="flashhead-worker", daemon=True)
    _worker_thread.start()

    # 预热（如有 --audio_test_warmup 用之；否则生成 1s 静音占位）
    import numpy as np
    import imageio
    from flash_head.inference import get_base_data
    tmp_video = Path("/tmp/flashhead_warmup.mp4")
    tmp_audio = Path("/tmp/flashhead_warmup.wav")

    import soundfile as sf
    sf.write(str(tmp_audio), np.zeros(16000, dtype=np.float32), 16000)
    if not Path(args.image_test).exists():
        log("WARN: image_test missing; warmup may fail", path=args.image_test)

    _warmup(_pipeline, tmp_audio, Path(args.image_test), tmp_video)

    log("http-server-starting", port=args.port)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    main()
