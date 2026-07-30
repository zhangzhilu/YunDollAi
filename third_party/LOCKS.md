# third_party/LOCKS.md — 第三方仓库锁定记录

> 锁定日期：2026-07-30。所有安装命令必须以锁定 Commit 的官方文档为准，禁止跟随 main 自动升级。

## 锁定仓库

| 仓库 | URL | Commit SHA | 锁定日期 | 许可证 | 本地补丁 |
| --- | --- | --- | --- | --- | --- |
| speech-to-speech | https://github.com/huggingface/speech-to-speech | `c49a249921c80ae02cf43f395876b562483621d2` (2026-07-30) | 2026-07-30 | Apache-2.0（仓库内 LICENSE） | 无 |
| SoulX-LiveAct | https://github.com/Soul-AILab/SoulX-LiveAct | `ac8579b907756f228e975922a5159765c93c6a34` (2026-06-15) | 2026-07-30 | ⚠️ **仓库根目录无 LICENSE 文件** | 无 |
| SageAttention（LiveAct 依赖） | https://github.com/thu-ml/SageAttention | 安装时锁定（见阶段5报告） | 待定 | 待核验 | 无 |

## 模型权重

| 模型 | 来源 | 许可证/协议 | 状态 |
| --- | --- | --- | --- |
| SoulX-LiveAct (18B: 14B Wan2.1 + 4B audio) | https://huggingface.co/Soul-AILab/LiveAct （魔搭镜像：https://modelscope.cn/models/Soul-AILab/LiveAct ） | 待核验（HF 模型卡片） | 未下载 |
| chinese-wav2vec2-base | https://huggingface.co/TencentGameMate/chinese-wav2vec2-base | 待核验 | 未下载 |
| Qwen3-TTS（可选本地 TTS） | https://github.com/QwenLM/Qwen3-TTS | 待核验 | 未引入 |

## ⚠️ 许可证风险（阶段0 发现，阻塞阶段5及对外演示）

1. **SoulX-LiveAct 代码仓库未附带 LICENSE 文件**（截至锁定 Commit `ac8579b`）。在作者明确授权条款前，代码使用权属不明确；模型权重另有模型卡片协议待核验。
2. 实施约束（《数字人女友项目V1.0》停止规则）：**许可证不明确时必须停止并报告**。因此阶段 5（官方基准）之后的对外发布/商用演示，必须先取得 SoulX-LiveAct 代码与模型权重的明确授权条款。
3. 行动项：在 HuggingFace 模型页与 GitHub Issues 核实授权条款，并将结论更新到本文件与阶段5报告。

## 官方基准参数（锁定 Commit `ac8579b` 的 README，单卡 RTX 5090 FP8 路径）

```bash
USE_CHANNELS_LAST_3D=1 CUDA_VISIBLE_DEVICES=0 \
python generate.py \
    --size 416*720 \
    --ckpt_dir MODEL_PATH \
    --wav2vec_dir chinese-wav2vec2-base \
    --fps 24 \
    --input_json examples/example.json \
    --fp8_kv_cache \
    --block_offload \
    --t5_cpu
```

依赖（官方 requirements.txt 锁定）：torch==2.8.0、torchaudio==2.8.0、torchvision==0.23.0、diffusers>=0.31.0、transformers>=4.49.0、xfuser==0.4.5、moviepy==1.0.3、decord、SageAttention（源码安装）、SoX（conda-forge）。环境：独立 conda env `liveact`，Python 3.10。

官方实测：单张 RTX 5090（FP8 KV Cache + CPU Model Offloading）约 6 FPS；双 H100/H200 约 20 FPS（720×416 或 512×512）。2026-05-27 加入 RTX 5090 FP4 GEMM 支持，无官方端到端 FPS。
