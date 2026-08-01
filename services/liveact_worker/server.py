#!/usr/bin/env python
"""LiveAct 常驻 HTTP 服务（阶段 5.4）：模型加载一次，多任务复用，禁止按请求冷启动。

- 双卡 SP：torchrun --nproc_per_node=2 启动，rank0 提供 HTTP，任务经
  dist.broadcast_object_list 分发给 rank1；SP 末段 all_gather 后各 rank 均持全量
  latent，仅 rank0 写盘（上游 generate.py 双 rank 重复写同一文件，见 LOCKS.md）。
- 推理循环移植自 generate.py@ac8579b，改动点（third_party 保持不补丁）：
  ① 每个新 job 清零 KV cache（上游跨 input_json 条目复用脏 KV）；
  ② 块边界经广播做取消/超时检查点，双 rank 同步退出，防 NCCL 挂死；
  ③ 输出无声视频（音频由上层 mux_response 统一混合，AGENTS §1）；
  ④ 同参考图的 CLIP/VAE 编码结果按 image 路径缓存（会话内每段复用）；
  ⑤ 可选 RIFE 插帧（Feature Flag：rife_interpolation_experimental）。
- 启动即自动预热（固定音频跑通全部块类型触发 torch.compile，首块 90–127s），
  /health 只在预热完成后返回 ready。

启动（conda env liveact，cwd=third_party/SoulX-LiveAct，见 Makefile liveact-up）：
  USE_CHANNELS_LAST_3D=1 LIVEACT_SP_ATTN=SAGE_AUTO CUDA_VISIBLE_DEVICES=0,1 \
  torchrun --nproc_per_node=2 --master_port 29500 \
    /root/YunDollAi/services/liveact_worker/server.py \
    --size 416*720 --ckpt_dir <LiveAct 权重> --wav2vec_dir <wav2vec> \
    --fps 12 --fp4_gemm --t5_cpu --block_offload --port 10098

协议（全部 JSON）：
  GET  /health   → {"status": "loading|warming|ready|busy|error", ...}
  POST /generate → {"job_id","image","audio","prompt","out_dir","timeout_s"}
                 ← {"status":"success|cancelled|timeout|failed","video_path","metrics"}
  POST /cancel   → {"job_id"}（块边界生效，幂等）
  POST /warmup   → 手动重预热（幂等，预热中返回 warming）

已知限制（5.4 接受，5.5 观测）：若某 rank 在块内（NCCL 集合通信中）异常退出，
另一 rank 可能阻塞至 NCCL 超时；依赖 torchrun 进程组整体退出 + 外部重启（Makefile
liveact-up / systemd），块边界检查点可覆盖块间异常这一常见情形。
"""

from __future__ import annotations

import argparse
import math
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

# LiveAct 官方仓库路径：其模块（util_liveact / wan / model_liveact / src ...）
# 以仓库根为 import 根，必须先入 sys.path 再 import（cwd 默认为仓库根，见 Makefile）。
LIVEACT_REPO = os.environ.get("LIVEACT_REPO_DIR", os.getcwd())
if LIVEACT_REPO not in sys.path:
    sys.path.insert(0, LIVEACT_REPO)

RANK = int(os.getenv("RANK", 0))
WORLD_SIZE = int(os.getenv("WORLD_SIZE", 1))
LOCAL_RANK = int(os.getenv("LOCAL_RANK", 0))

# 本仓库根（server.py 位于 services/liveact_worker/ 下）。服务进程不得依赖启动
# cwd：2026-08-01 实测 cwd=/root 启动时 job 里的相对路径 data/system_assets/...
# Image.open 直接 FileNotFoundError，双 rank 接连崩溃（见 _run_one 注释）。
REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_job_paths(job: dict) -> None:
    """image/audio/out_dir 相对路径 → 以仓库根为基准解析（就地修改）。"""
    for key in ("image", "audio", "out_dir"):
        p = Path(job[key])
        if not p.is_absolute():
            job[key] = str(REPO_ROOT / p)


def log(msg: str, **kv) -> None:
    extra = " ".join(f"{k}={v}" for k, v in kv.items())
    print(f"[liveact-server r{RANK}] {time.strftime('%H:%M:%S')} {msg} {extra}", flush=True)


# 诊断打印（2026-08-01 噪点排查）：默认关，避免入仓后每个 liveact job 自动写 PNG + VAE 自重建影响性能。
# 打开方式：LIVEACT_DEBUG_STATS=1 启动服务（或 LIVEACT_DEBUG_STATS=1 ./run_liveact.sh）。
# 设计约束：诊断代码任何异常都不许影响推理本体（全部 try/except 兜底）。
DEBUG_STATS = os.environ.get("LIVEACT_DEBUG_STATS", "0") == "1"


def _tstats(name: str, t, **kv) -> None:
    """张量体检：shape/mean/std/min/max/nan/inf 一行留痕。双 rank 各自打印（r0/r1 可互验）。"""
    if not DEBUG_STATS:
        return
    try:
        import torch as _th

        f = t.detach().float()
        log(
            f"stats {name}",
            shape="x".join(str(s) for s in t.shape),
            mean=f"{f.mean().item():.4f}",
            std=f"{f.std().item():.4f}",
            min=f"{f.min().item():.3f}",
            max=f"{f.max().item():.3f}",
            nan=int(_th.isnan(f).sum()),
            inf=int(_th.isinf(f).sum()),
            **kv,
        )
    except Exception as exc:
        log(f"stats {name} failed", err=repr(exc)[:120])


def _dump_png(path, frame_u8, **kv) -> None:
    """[3,H,W] uint8 帧存 PNG（GPU 张量亦可）。只 rank0 写盘，防双 rank 写同一文件。"""
    if not DEBUG_STATS or RANK != 0:
        return
    try:
        import imageio.v2 as imageio

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        imageio.imwrite(str(path), frame_u8.detach().permute(1, 2, 0).cpu().numpy())
        log("dump png", path=str(path), **kv)
    except Exception as exc:
        log("dump png failed", path=str(path), err=repr(exc)[:120])


def _f01_to_u8(t3hw):
    """[-1,1] float [3,H,W] → uint8 [3,H,W]（非原位，不改输入）。"""
    import torch as _th

    return ((t3hw.float() + 1.0) / 2).clamp(0, 1).mul(255).round().to(_th.uint8)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="LiveAct persistent HTTP server (dual-GPU SP)")
    # —— 与 generate.py 对齐的推理参数 ——
    p.add_argument("--size", type=str, default="416*720")
    p.add_argument("--ckpt_dir", type=str, required=True)
    p.add_argument("--wav2vec_dir", type=str, required=True)
    p.add_argument("--fps", type=int, default=12, help="生成端 fps（低帧率档经 RIFE 插回目标 fps）")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--audio_cfg", type=float, default=1.0)
    p.add_argument("--t5_cpu", action="store_true", default=False)
    p.add_argument("--offload_cache", action="store_true", default=False)
    p.add_argument(
        "--fp8_kv_cache",
        action="store_true",
        default=False,
        help="双卡 SP 勿用（上游 dtype 缺陷，见 LOCKS.md）",
    )
    p.add_argument("--fp4_gemm", action="store_true", default=False)
    p.add_argument("--fp8_gemm", action="store_true", default=False)
    p.add_argument("--block_offload", action="store_true", default=False)
    p.add_argument("--mean_memory", action="store_true", default=False)
    # —— 服务参数 ——
    p.add_argument("--host", type=str, default="127.0.0.1")
    p.add_argument("--port", type=int, default=10098)
    p.add_argument(
        "--warmup_image", type=str, default=str(Path(LIVEACT_REPO) / "examples" / "image" / "1.png")
    )
    p.add_argument(
        "--warmup_audio", type=str, default=str(Path(LIVEACT_REPO) / "examples" / "audio" / "smoke_6s.wav")
    )
    p.add_argument(
        "--skip_warmup",
        action="store_true",
        default=False,
        help="仅调试：跳过启动预热（torch.compile 将在首个真实任务上编译）",
    )
    # —— RIFE 插帧（实验 flag 对应；不传即关闭）——
    p.add_argument(
        "--rife_model", type=str, default="", help="RIFE 权重目录（LightX2V RIFEWrapper）；空 = 不插帧"
    )
    p.add_argument("--rife_target_fps", type=int, default=24)
    return p.parse_args()


class JobCancelled(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # cancelled / timeout / failed


# ---------------------------------------------------------------------------
# 模型装载（移植自 generate.py@ac8579b generate() 的 setup 段）
# ---------------------------------------------------------------------------


def setup_model(args) -> dict:
    import torch
    import torch.distributed as dist
    from torchvision import transforms

    device = LOCAL_RANK
    control_pg = None
    if WORLD_SIZE > 1:
        torch.cuda.set_device(LOCAL_RANK)
        dist.init_process_group(backend="nccl", init_method="env://", rank=RANK, world_size=WORLD_SIZE)
        # 控制面（任务/检查点广播）走独立的 gloo(CPU) 进程组：NCCL 看门狗默认
        # 10 分钟超时，rank1 在 NCCL 广播里空等任务会被判"集合通信超时"整组
        # 拖死（2026-07-31 实测：取消后空闲 10 分钟服务自毁）。gloo 无 GPU
        # 看门狗；超时设 7 天 = 会话间任意空闲不死。模型前向集合通信仍走
        # NCCL 默认组，真挂死照旧响亮崩溃。
        from datetime import timedelta

        control_pg = dist.new_group(backend="gloo", timeout=timedelta(days=7))
        from xfuser.core.distributed import (
            init_distributed_environment,
            initialize_model_parallel,
        )

        init_distributed_environment(rank=dist.get_rank(), world_size=dist.get_world_size())
        initialize_model_parallel(
            sequence_parallel_degree=dist.get_world_size(), ring_degree=1, ulysses_degree=WORLD_SIZE
        )
        from model_liveact.model_memory_sp import WanModel
    else:
        from model_liveact.model_memory import WanModel

    from fp4_gemm import FP4GemmOptions, enable_fp4_gemm
    from fp8_gemm import FP8GemmOptions, enable_fp8_gemm
    from lightx2v.models.video_encoders.hf.wan.vae import WanVAE as LightVAE
    from src.audio_analysis.wav2vec2 import Wav2Vec2Model
    from transformers import Wav2Vec2FeatureExtractor
    from util_liveact import center_rescale_crop_keep_ratio
    from wan.modules.clip import CLIPModel
    from wan.modules.t5 import T5EncoderModel

    torch.backends.cudnn.benchmark = True
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = True
    torch.backends.cudnn.allow_tf32 = True

    width, height = [int(_) for _ in args.size.split("*")]
    fps = args.fps
    vae_stride = (4, 8, 8)
    patch_size = (1, 2, 2)
    timesteps = [
        torch.tensor([_]).to(device, dtype=torch.float32) for _ in [1000.0, 937.5, 833.33333333, 0.0]
    ]
    blksz_lst = [6, 8]
    frame_len = (height // (patch_size[1] * vae_stride[1])) * (width // (patch_size[2] * vae_stride[2]))
    kv_cache_tokens = frame_len * sum(blksz_lst) // WORLD_SIZE
    kv_cache_device = "cpu" if args.offload_cache else device
    kv_cache_dtype = torch.float8_e4m3fn if args.fp8_kv_cache else torch.bfloat16
    kv_scale_shape = (1, kv_cache_tokens, 40, 1)

    def _new_kv_cache():
        return {
            i: {
                layer_id: {
                    "k": torch.zeros(
                        [1, kv_cache_tokens, 40, 128], dtype=kv_cache_dtype, device=kv_cache_device
                    ),
                    "v": torch.zeros(
                        [1, kv_cache_tokens, 40, 128], dtype=kv_cache_dtype, device=kv_cache_device
                    ),
                    "k_scale": torch.ones(kv_scale_shape, dtype=torch.float32, device=kv_cache_device)
                    if args.fp8_kv_cache
                    else None,
                    "v_scale": torch.ones(kv_scale_shape, dtype=torch.float32, device=kv_cache_device)
                    if args.fp8_kv_cache
                    else None,
                    "mean_memory": args.mean_memory,
                    "offload_cache": args.offload_cache,
                    "fp8_kv_cache": args.fp8_kv_cache,
                }
                for layer_id in range(40)
            }
            for i in range(len(timesteps) - 1)
        }

    kv_cache = _new_kv_cache()
    kv_cache_null_audio = _new_kv_cache() if args.audio_cfg > 1.0 else None

    log("loading WanModel ...")
    wan_i2v_model = WanModel.from_pretrained(
        args.ckpt_dir, torch_dtype=torch.bfloat16, low_cpu_mem_usage=False
    )
    wan_i2v_model = wan_i2v_model.to(dtype=torch.bfloat16)
    for n in range(40):
        wan_i2v_model.blocks[n].self_attn.init_kvidx(frame_len, WORLD_SIZE)

    vae = LightVAE(
        vae_path=os.path.join(args.ckpt_dir, "Wan2.1_VAE.pth"),
        dtype=torch.bfloat16,
        device=device,
        use_lightvae=False,
        parallel=(WORLD_SIZE > 1),
    )
    clip = CLIPModel(
        checkpoint_path=os.path.join(
            args.ckpt_dir, "models_clip_open-clip-xlm-roberta-large-vit-huge-14.pth"
        ),
        tokenizer_path=os.path.join(args.ckpt_dir, "xlm-roberta-large"),
        dtype=torch.bfloat16,
        device=device,
    )
    clip.model = clip.model.to(device, dtype=torch.bfloat16)
    text_encoder = T5EncoderModel(
        text_len=512,
        dtype=torch.bfloat16,
        device="cpu" if args.t5_cpu else device,
        checkpoint_path=os.path.join(args.ckpt_dir, "models_t5_umt5-xxl-enc-bf16.pth"),
        tokenizer_path=os.path.join(args.ckpt_dir, "google/umt5-xxl"),
    )
    audio_encoder = (
        Wav2Vec2Model.from_pretrained(args.wav2vec_dir, local_files_only=True, torch_dtype=torch.bfloat16)
        .to(device, dtype=torch.bfloat16)
        .eval()
    )
    wav2vec_feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(
        args.wav2vec_dir, local_files_only=True
    )
    audio_encoder.feature_extractor._freeze_parameters()

    wan_i2v_model.freqs = wan_i2v_model.freqs.to(device)
    for _model in [wan_i2v_model, clip.model, audio_encoder, vae.model]:
        for param in _model.parameters():
            param.requires_grad = False

    if args.fp8_gemm:
        enable_fp8_gemm(wan_i2v_model, options=FP8GemmOptions())
    if args.fp4_gemm:
        log("enabling FP4 GEMM ...")
        enable_fp4_gemm(
            wan_i2v_model, options=FP4GemmOptions(), module_filter=lambda name, _m: "blocks." in name
        )
    if args.block_offload:
        for name, child in wan_i2v_model.named_children():
            if name != "blocks":
                child.to(device)
        wan_i2v_model.enable_block_offload(onload_device=torch.device(f"cuda:{device}"))
    else:
        wan_i2v_model = wan_i2v_model.to(device)
    wan_i2v_model.eval()
    wan_i2v_model = torch.compile(wan_i2v_model)
    vae.model.eval()
    vae.encode = torch.compile(vae.encode)

    torch.cuda.empty_cache()
    torch.cuda.ipc_collect()

    transform = transforms.Compose(
        [
            transforms.Lambda(lambda im: center_rescale_crop_keep_ratio(im, (height, width))),
            transforms.ToTensor(),
            transforms.Resize((height, width)),
            transforms.Normalize([0.5, 0.5, 0.5], [0.5, 0.5, 0.5]),
        ]
    )

    rife = None
    if args.rife_model and RANK == 0:
        from lightx2v.models.vfi.rife.rife_comfyui_wrapper import RIFEWrapper

        log("loading RIFE ...", model=args.rife_model)
        rife = RIFEWrapper(args.rife_model, device=torch.device(f"cuda:{device}"))

    log(
        "setup done",
        size=args.size,
        fps=fps,
        world_size=WORLD_SIZE,
        fp4=args.fp4_gemm,
        block_offload=args.block_offload,
        rife=bool(args.rife_model),
        attn=os.environ.get("LIVEACT_SP_ATTN", "SAGE_FP8_SM90(上游默认)"),
        debug_stats=DEBUG_STATS,
    )
    return {
        "device": device,
        "width": width,
        "height": height,
        "fps": fps,
        "vae_stride": vae_stride,
        "timesteps": timesteps,
        "blksz_lst": blksz_lst,
        "frame_len": frame_len,
        "kv_cache": kv_cache,
        "kv_cache_null_audio": kv_cache_null_audio,
        "model": wan_i2v_model,
        "vae": vae,
        "clip": clip,
        "text_encoder": text_encoder,
        "audio_encoder": audio_encoder,
        "wav2vec_fe": wav2vec_feature_extractor,
        "transform": transform,
        "rife": rife,
        "control_pg": control_pg,  # 控制面 gloo 组（None = 单卡）
        "image_cache": {},  # image_path -> (clip_context, y, ref_target_masks)
    }


def _reset_kv_cache(kv_cache) -> None:
    """新 job 前清零 KV cache（上游跨条目复用脏 KV 会串味到上一段音频）。"""
    for step in kv_cache.values():
        for layer in step.values():
            layer["k"].zero_()
            layer["v"].zero_()
            if layer.get("k_scale") is not None:
                layer["k_scale"].fill_(1.0)
                layer["v_scale"].fill_(1.0)


# ---------------------------------------------------------------------------
# 单任务推理（移植自 generate.py@ac8579b 的 per-item 循环，见模块 docstring 改动清单）
# ---------------------------------------------------------------------------


def run_job(ctx, args, job: dict, checkpoint) -> dict:
    """checkpoint() 在每块边界调用，返回 None 继续 / 返回原因串则抛 JobCancelled。"""
    import torch
    import torchaudio
    import torchaudio.transforms as T
    from PIL import Image
    from util_liveact import get_audio_emb, get_embedding, get_msk

    device = ctx["device"]
    height, width, fps = ctx["height"], ctx["width"], ctx["fps"]
    vae_stride, blksz_lst, timesteps = ctx["vae_stride"], ctx["blksz_lst"], ctx["timesteps"]
    model, vae, clip = ctx["model"], ctx["vae"], ctx["clip"]
    t0_job = time.perf_counter()

    _reset_kv_cache(ctx["kv_cache"])
    if ctx["kv_cache_null_audio"] is not None:
        _reset_kv_cache(ctx["kv_cache_null_audio"])

    prompt = job["prompt"]
    context = [
        ctx["text_encoder"](texts=prompt, device="cpu" if args.t5_cpu else device)[0].to(
            device, dtype=torch.bfloat16
        )
    ]
    _tstats("text_ctx", context[0], job_id=job["job_id"])

    # 参考图编码缓存：同会话每段的 CLIP/VAE 输入完全相同
    cached = ctx["image_cache"].get(job["image"])
    if cached is None:
        image = Image.open(job["image"]).convert("RGB")
        cond_image = ctx["transform"](image).unsqueeze(1).unsqueeze(0).to(device, torch.bfloat16)
        clip.model.to(device)
        clip_context = clip.visual(cond_image)
        clip.model.cpu()
        torch.cuda.empty_cache()
        ref_target_masks = torch.ones(3, height // vae_stride[1], width // vae_stride[2]).to(
            device, torch.bfloat16
        )
        frame_num = (sum(blksz_lst) - 1) * 4 + 1
        msk = get_msk(frame_num, cond_image, vae_stride, device)
        video_frames = torch.zeros(1, cond_image.shape[1], frame_num - cond_image.shape[2], height, width).to(
            cond_image.device, cond_image.dtype
        )
        padding = torch.concat([cond_image, video_frames], dim=2)
        y = vae.encode(padding.to(vae.device)).to(model.device).unsqueeze(0)
        y = torch.concat([msk, y], dim=1)
        cached = (clip_context, y, ref_target_masks)
        if len(ctx["image_cache"]) >= 4:  # 上限 4 份，防长时间运行膨胀
            ctx["image_cache"].clear()
        ctx["image_cache"][job["image"]] = cached
        log("image encoded (cache miss)", job_id=job["job_id"])
        # —— 噪点排查探针：条件链路体检 + VAE 自重建（双 rank 都跑，
        #    vae 可能是并行集合算子，只跑单边会挂对端；写图仅 rank0）——
        _tstats("cond_image", cond_image, job_id=job["job_id"])
        _tstats("clip_fea", clip_context, job_id=job["job_id"])
        _tstats("cond_msk", msk, job_id=job["job_id"])
        _tstats("cond_y", y, job_id=job["job_id"])
        if DEBUG_STATS:
            try:
                rec = vae.decode(vae.encode(cond_image.to(vae.device)))
                _tstats("vae_recon", rec, job_id=job["job_id"])
                out_dir = Path(job["out_dir"])
                _dump_png(out_dir / f"{job['job_id']}_vaerecon.png", _f01_to_u8(rec[0, :, 0]))
                _dump_png(out_dir / f"{job['job_id']}_condsrc.png", _f01_to_u8(cond_image[0, :, 0]))
            except Exception as exc:
                log("vae recon probe failed", job_id=job["job_id"], err=repr(exc)[:200])
    clip_context, y, ref_target_masks = cached
    frame_num = (sum(blksz_lst) - 1) * 4 + 1

    audio_ori, sr_ori = torchaudio.load(job["audio"])

    def resample_audio(audio, sr):
        rate = 25 / fps
        y_, sr_ = torchaudio.sox_effects.apply_effects_tensor(audio, sr, [["tempo", f"{rate}"]])
        return T.Resample(sr_, 16000)(y_) * 3.0, 16000

    audio, _sr = resample_audio(audio_ori, sr_ori)
    audio_embedding = get_embedding(audio[0], ctx["wav2vec_fe"], ctx["audio_encoder"], device=device)
    audio_len = audio_ori.size(1) / sr_ori
    _tstats("audio_embedding", audio_embedding, job_id=job["job_id"])

    # 出片帧数必须对齐音频时长（阶段 5.5 实测：官方公式把首块也按 32 帧计，
    # 实际首块仅 21 帧——音频 ≤2.67s 时少出 11 帧吞掉句尾语音；>2.67s 时又多出
    # 近 1 秒超出音频，mux 后音画时长差 >100ms 被 validate 丢段）。
    # 块量化生成只能按整块出，这里生成到覆盖目标后在下文裁到精确帧数（误差 ≤1 帧）。
    target_frames = math.ceil(audio_len * fps)
    first_block_frames = (blksz_lst[0] - 1) * vae_stride[0] + 1  # 21
    cont_block_frames = blksz_lst[-1] * vae_stride[0]  # 32
    iter_total_num = 1 + max(0, math.ceil((target_frames - first_block_frames) / cont_block_frames))
    gen_video_list = []
    prev_latent = None
    block_ms: list[float] = []
    torch.manual_seed(args.seed)
    log(
        "job start",
        job_id=job["job_id"],
        blocks=iter_total_num,
        audio_s=round(audio_len, 2),
        prompt=prompt[:24],
    )
    log(
        "job config",
        job_id=job["job_id"],
        seed=args.seed,
        audio_cfg=args.audio_cfg,
        fp4=args.fp4_gemm,
        fp8_kv=args.fp8_kv_cache,
        attn=os.environ.get("LIVEACT_SP_ATTN", "SAGE_FP8_SM90(上游默认)"),
        size=args.size,
        fps=fps,
        timesteps=[float(t[0]) for t in timesteps],
        blksz=blksz_lst,
    )

    for blk in range(iter_total_num):
        reason = checkpoint()  # 块边界：取消/超时/对端失败，双 rank 同步
        if reason is not None:
            raise JobCancelled(reason)
        t1 = time.perf_counter()
        audio_start_idx, audio_end_idx = 0, frame_num
        if (blk - 1) * blksz_lst[-1] * vae_stride[0] > 0:
            audio_start_idx += (blk - 1) * blksz_lst[-1] * vae_stride[0]
            audio_end_idx += (blk - 1) * blksz_lst[-1] * vae_stride[0]
        audio_embs = get_audio_emb(audio_embedding, audio_start_idx, audio_end_idx, device)
        y_cut = y[:, :, : frame_num // 4 + 1, ...]
        _tstats("audio_embs", audio_embs, job_id=job["job_id"], blk=blk)

        with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16):
            f = blk if blk <= 1 else 1
            latent = torch.randn(
                16,
                blksz_lst[f],
                height // vae_stride[1],
                width // vae_stride[2],
                dtype=torch.bfloat16,
                device=device,
            )
            _tstats("latent_init", latent, job_id=job["job_id"], blk=blk)
            for i in range(len(timesteps) - 1):
                timestep = timesteps[i]
                arg_c = {
                    "context": context,
                    "clip_fea": clip_context,
                    "ref_target_masks": ref_target_masks,
                    "audio": audio_embs,
                    "y": y_cut[:, :, sum(blksz_lst[:f]) : sum(blksz_lst[: f + 1])],
                    "start_idx": sum(blksz_lst[:f]) * ctx["frame_len"],
                    "end_idx": sum(blksz_lst[: f + 1]) * ctx["frame_len"],
                    "update_cache": blk > 1,
                }
                noise_pred = model(
                    [latent.to(device)],
                    t=timestep,
                    kv_cache=ctx["kv_cache"][i],
                    skip_audio=i not in [1, 2],
                    **arg_c,
                )[0]
                if args.audio_cfg > 1.0 and i in [1, 2]:
                    arg_null = {
                        "context": context,
                        "clip_fea": clip_context,
                        "ref_target_masks": ref_target_masks,
                        "audio": torch.zeros_like(audio_embs),
                        "y": y_cut[:, :, sum(blksz_lst[:f]) : sum(blksz_lst[: f + 1])],
                        "start_idx": sum(blksz_lst[:f]) * ctx["frame_len"],
                        "end_idx": sum(blksz_lst[: f + 1]) * ctx["frame_len"],
                        "update_cache": blk > 1,
                    }
                    noise_pred_null = model(
                        [latent.to(device)], t=timestep, kv_cache=ctx["kv_cache_null_audio"][i], **arg_null
                    )[0]
                    noise_pred = noise_pred_null + args.audio_cfg * (noise_pred - noise_pred_null)
                x0_pred = latent + (-noise_pred) * (timesteps[i][0] / 1000 - 0.0)
                latent = (1 - timesteps[i + 1][0] / 1000) * x0_pred + torch.randn_like(x0_pred) * (
                    timesteps[i + 1][0] / 1000
                )
                _tstats(f"noise_pred_s{i}", noise_pred, job_id=job["job_id"], blk=blk)
                _tstats(f"x0_pred_s{i}", x0_pred, job_id=job["job_id"], blk=blk)
            _tstats("latent_final", latent, job_id=job["job_id"], blk=blk)
            if f == 0:
                _videos = vae.decode(latent.squeeze(0))
            else:
                _latent = torch.concat([prev_latent[:, -3:], latent], dim=1)
                _videos = vae.decode(_latent.squeeze(0))[:, :, 9:]
            prev_latent = latent
            _tstats("videos", _videos, job_id=job["job_id"], blk=blk)
            # GPU 上直接归一化到 uint8：torchrun 强制 OMP_NUM_THREADS=1，
            # CPU bf16 逐元素运算是单线程模拟（实测 ~30s/6s 视频），必须在 GPU 完成
            _u8 = ((_videos + 1.0) / 2).clamp_(0, 1).mul_(255).round_().to(torch.uint8)
            gen_video_list.append(_u8.cpu())
            if blk == 0:  # 首块首帧存图：无需浏览器即可肉眼确认出片质量
                _dump_png(
                    Path(job["out_dir"]) / f"{job['job_id']}_blk0_f0.png", _u8[0, :, 0], job_id=job["job_id"]
                )
        torch.cuda.synchronize()
        block_ms.append((time.perf_counter() - t1) * 1000)
        log("block done", job_id=job["job_id"], blk=blk, ms=round(block_ms[-1], 1))

    t_post = time.perf_counter()
    videos_u8 = torch.concat(gen_video_list, dim=2).permute((0, 2, 3, 4, 1))[0]  # [F,H,W,C] uint8
    # 裁到音频目标帧数：块尾超出音频的帧是静音外推（嘴型空窗），留着会让
    # mux 后音画时长差破 100ms 校验线（误差 ≤1 帧，RIFE 后 ≤2 帧 ≈83ms 内）
    if videos_u8.shape[0] > target_frames:
        log("trim to audio", job_id=job["job_id"], from_frames=int(videos_u8.shape[0]), to=target_frames)
        videos_u8 = videos_u8[:target_frames]

    out_fps = fps
    rife_ms = 0.0
    if ctx["rife"] is not None and RANK == 0:
        t_r = time.perf_counter()
        videos_f = videos_u8.to(device).float().div_(255)  # RIFE 输入 [0,1] float
        videos_f = ctx["rife"].interpolate_frames(
            videos_f, source_fps=float(fps), target_fps=float(args.rife_target_fps)
        )
        videos_u8 = (
            videos_f.to(device).mul_(255).round_().clamp_(0, 255).to(torch.uint8).cpu()
        )
        out_fps = args.rife_target_fps
        rife_ms = (time.perf_counter() - t_r) * 1000
        log("rife done", job_id=job["job_id"], ms=round(rife_ms, 1), frames=int(videos_u8.shape[0]))

    video_path = None
    export_ms = 0.0
    if RANK == 0:
        import imageio

        out_dir = Path(job["out_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        video_path = out_dir / f"{job['job_id']}_no_audio.mp4"
        t_e = time.perf_counter()
        with imageio.get_writer(str(video_path), fps=out_fps, quality=8) as writer:
            for frame in videos_u8.numpy():  # uint8 直写，绕开 diffusers 的 float×255 路径
                writer.append_data(frame)
        export_ms = (time.perf_counter() - t_e) * 1000
    torch.cuda.synchronize()
    log("post done", job_id=job["job_id"], post_ms=round((time.perf_counter() - t_post) * 1000, 1),
        export_ms=round(export_ms, 1))

    return {
        "video_path": str(video_path) if video_path else None,
        "metrics": {
            "liveact_ms": (time.perf_counter() - t0_job) * 1000,
            "block_ms": block_ms,
            "rife_ms": rife_ms,
            "export_ms": export_ms,
            "audio_s": audio_len,
            "gen_fps": fps,
            "out_fps": out_fps,
            "blocks": iter_total_num,
            "mode": "real",
        },
    }


# ---------------------------------------------------------------------------
# 双 rank 协同：rank0 HTTP → 任务广播 → 双 rank 推理 → rank0 写盘
# ---------------------------------------------------------------------------


class Server:
    def __init__(self, args) -> None:
        self.args = args
        self.state = "loading"  # loading|warming|ready|busy|error
        self.error_detail = ""
        self.job_queue: queue.Queue = queue.Queue(maxsize=1)
        self.results: dict[str, dict] = {}
        self.result_events: dict[str, threading.Event] = {}
        self.cancel_flags: dict[str, threading.Event] = {}
        self.current_job_id: str | None = None
        self.ctx = None

    def _bcast(self, obj: list):
        import torch.distributed as dist

        if WORLD_SIZE > 1:
            # 控制面走 gloo（CPU）：NCCL 看门狗 10min 超时会把"空等任务"误判为
            # 集合通信超时拖死全组；模型前向集合通信仍在 NCCL 默认组。
            dist.broadcast_object_list(obj, src=0, group=self.ctx["control_pg"])
        return obj[0]

    def _make_checkpoint(self, job_id: str, deadline: float):
        """rank0：判定取消/超时并把结论广播给其余 rank；rankN：只收结论。"""
        cancel_ev = self.cancel_flags.setdefault(job_id, threading.Event())

        def checkpoint() -> str | None:
            reason = None
            if RANK == 0:
                if cancel_ev.is_set():
                    reason = "cancelled"
                elif time.perf_counter() > deadline:
                    reason = "timeout"
            if WORLD_SIZE > 1:
                reason = self._bcast([reason])
                if isinstance(reason, dict):
                    # rank0 的失败通知（{"cmd": "failed"}）插进了检查点广播：
                    # 本 rank 正阻塞在块边界，视为失败抛 JobCancelled 收尾
                    reason = "failed"
            return reason

        return checkpoint

    def _run_one(self, job: dict) -> dict:
        _resolve_job_paths(job)  # 相对路径以仓库根解析：服务不依赖启动 cwd
        job_id = job["job_id"]
        deadline = time.perf_counter() + float(job.get("timeout_s", 180))
        checkpoint = self._make_checkpoint(job_id, deadline)
        try:
            out = run_job(self.ctx, self.args, job, checkpoint)
            return {"status": "success", **out}
        except JobCancelled as exc:
            return {"status": exc.reason, "video_path": None, "metrics": {}}
        except Exception as exc:  # 真失败必须留痕，禁止假成功
            log("job exception", job_id=job_id, err=repr(exc))
            traceback.print_exc()
            if RANK == 0 and WORLD_SIZE > 1:
                # 释放正阻塞在块边界检查点的其余 rank，防协议错位挂死。
                # 必须是结构化 cmd：其余 rank 也可能已回到顶层循环等下一任务
                # （2026-08-01 双 rank 同点失败时裸字符串 "failed" 让 rank1
                # msg.get 崩溃 → gloo 断连 → 全组死亡）。
                self._bcast([{"cmd": "failed"}])
            return {"status": "failed", "video_path": None, "metrics": {"error": repr(exc)[-400:]}}

    def loop_rank0(self) -> None:
        while True:
            job = self.job_queue.get()
            if job.get("cmd") == "shutdown":
                self._bcast([job])
                return
            job_id = job["job_id"]
            is_warmup = job_id.startswith("warmup-")
            self.current_job_id = job_id
            self.state = "warming" if is_warmup else "busy"
            self._bcast([{"cmd": "generate", "job": job}])
            result = self._run_one(job)
            if is_warmup:
                if result["status"] == "success":
                    log("warmup done", ms=round(result["metrics"].get("liveact_ms", 0), 1))
                    shutil.rmtree(job["out_dir"], ignore_errors=True)
                else:
                    self.error_detail = f"warmup {result['status']}: {result['metrics'].get('error', '')}"
                    log("warmup failed", detail=self.error_detail)
            result["job_id"] = job_id
            self.results[job_id] = result
            self.current_job_id = None
            self.state = "ready"
            self.cancel_flags.pop(job_id, None)
            ev = self.result_events.get(job_id)
            if ev is not None:
                ev.set()

    def loop_rankN(self) -> None:
        while True:
            msg = self._bcast([None])
            if not isinstance(msg, dict):
                continue  # 防御：控制面只传 dict（None = 占位接收）
            if msg.get("cmd") == "shutdown":
                return
            if msg.get("cmd") == "failed":
                # rank0 任务失败的通知：本 rank 未阻塞在检查点（已在等下一任务），忽略
                continue
            if msg.get("cmd") == "generate":
                self._run_one(msg["job"])

    def submit_warmup(self) -> None:
        self.state = "warming"
        self.job_queue.put(
            {
                "cmd": "generate",
                "job_id": f"warmup-{int(time.time())}",
                "image": self.args.warmup_image,
                "audio": self.args.warmup_audio,
                "prompt": "一个人在说话",
                "out_dir": tempfile.mkdtemp(prefix="liveact_warmup_"),
                "timeout_s": 1800,  # torch.compile 首块 90–127s，预热不许按任务超时砍
            }
        )


# ---------------------------------------------------------------------------
# HTTP 层（仅 rank0）
# ---------------------------------------------------------------------------


def create_app(server: Server):
    from fastapi import FastAPI, HTTPException

    app = FastAPI(title="liveact-server")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": server.state,
            "error": server.error_detail,
            "world_size": WORLD_SIZE,
            "fps": server.args.fps,
            "rife": bool(server.args.rife_model),
            "current_job": server.current_job_id,
        }

    @app.post("/generate")
    def generate(job: dict) -> dict:
        if server.state != "ready":
            raise HTTPException(
                status_code=503, detail=f"server not ready: {server.state} {server.error_detail}"
            )
        for key in ("job_id", "image", "audio", "prompt", "out_dir"):
            if not job.get(key):
                raise HTTPException(status_code=400, detail=f"missing field: {key}")
        ev = threading.Event()
        server.result_events[job["job_id"]] = ev
        try:
            server.job_queue.put_nowait(job)
        except queue.Full:
            server.result_events.pop(job["job_id"], None)
            raise HTTPException(status_code=409, detail="GPU_BUSY: 已有活跃生成任务") from None
        timeout = float(job.get("timeout_s", 180)) + 30  # 导出与调度余量
        if not ev.wait(timeout):
            raise HTTPException(status_code=504, detail="generate wait timeout")
        server.result_events.pop(job["job_id"], None)
        return server.results.pop(job["job_id"], {"status": "failed", "metrics": {"error": "result lost"}})

    @app.post("/cancel")
    def cancel(body: dict) -> dict:
        job_id = body.get("job_id", "")
        if not job_id:
            raise HTTPException(status_code=400, detail="missing field: job_id")
        # setdefault：任务可能还在队列里未开始（标志在 _make_checkpoint 才建）
        server.cancel_flags.setdefault(job_id, threading.Event()).set()
        return {"cancelled": job_id, "was_active": server.current_job_id == job_id}

    @app.post("/warmup")
    def warmup() -> dict:
        if server.state == "warming":
            return {"status": "warming", "detail": "already in progress"}
        if server.state == "busy":
            raise HTTPException(status_code=409, detail="GPU_BUSY: 任务进行中")
        threading.Thread(target=server.submit_warmup, daemon=True).start()
        return {"status": "warming"}

    return app


def main() -> None:
    args = _parse_args()
    server = Server(args)

    if RANK == 0:  # HTTP 先于模型装载启动，/health 全程可见 loading/warming/error
        import uvicorn

        threading.Thread(
            target=uvicorn.run,
            kwargs={"app": create_app(server), "host": args.host, "port": args.port, "log_level": "warning"},
            daemon=True,
        ).start()

    try:
        server.ctx = setup_model(args)
    except Exception as exc:
        server.state = "error"
        server.error_detail = repr(exc)[-400:]
        log("setup failed", err=server.error_detail)
        traceback.print_exc()
        if RANK == 0:  # HTTP 保持在线暴露 error 状态，便于排障
            threading.Event().wait()
        return

    if RANK == 0:
        if args.skip_warmup:
            server.state = "ready"
        else:
            server.submit_warmup()
        server.loop_rank0()
    else:
        server.loop_rankN()

    import torch.distributed as dist

    if dist.is_initialized():
        dist.destroy_process_group()


if __name__ == "__main__":
    main()
