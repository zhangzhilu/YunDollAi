# 实施计划 — 当前阶段、完成项、阻塞项、下一步

> 每阶段完成后更新本文件并输出 `docs/stages/stage-N-report.md`。最后更新：2026-08-01。

## 阶段总览

| 阶段 | 主题 | 状态 | 报告 |
| --- | --- | --- | --- |
| 0 | 硬件、版本与授权锁定 | ✅ 完成（含 1 项许可证阻塞上报） | [stage-0-report](stages/stage-0-report.md) |
| 1 | 语音基础链路 | ✅ 完成（真实 Provider 验收通过：10 轮连续对话 + 端到端真实语音轮次；2026-08-01 LLM 由 Kimi 切到 MiniMax，Stage 1 需复核） | [stage-1-report](stages/stage-1-report.md) |
| 2 | 默认角色与资产目录 | ✅ 完成（合成占位已替换：照片形象 + Qwen3-TTS 真实音色） | [stage-2-report](stages/stage-2-report.md) |
| 3 | 网页与选择业务 | ✅ 完成（真机麦克风待 HTTPS 实测；对话页已按 界面.png 沉浸式改版） | [stage-3-report](stages/stage-3-report.md) |
| 4 | 自定义照片与声音 | ⬜ 未开始（声音克隆候选择机） | — |
| 5 | **FlashHead Lite 服务化与基准**（GPU0 单卡，2026-08-01 用户拍板反转） | 🔄 重启（5.5 节原 LiveAct 验收废弃；本阶段改写子步骤） | — |
| 6 | 状态素材与短句媒体 | ⬜ 未开始 | — |
| 7 | 完整状态机 | ⬜ 未开始 | — |
| 8 | 公网发布 | ⬜ 未开始 | — |
| 9 | 实验优化（FP4 / RIFE / 流式 demo 与降级） | ⬜ 未开始 | — |

> 注：阶段 0 上报的 1 项许可证阻塞（B1）已于 2026-07-31 由用户拍板解除，见「已解除」。

## 阶段 5 — FlashHead Lite 服务化与基准（2026-08-01 重启）

> **历史背景**：2026-07-31 拍板的"LiveAct FP4 + 双卡 + RIFE×2"路线（5.0/5.1/5.2/5.4 完成）已由用户在 2026-08-01 拍板作废，全 LiveAct 子步骤归档到 **5.H 废案**。新方案以 **SoulX-FlashHead Lite**（轻量流式）替换 LiveAct，固定单卡 GPU0；GPU1 让给 Qwen3-TTS。本节是新主计划。

### 5.0 目标产出

- `data/models/SoulX-FlashHead-1_3B/Model_Lite` + `data/models/wav2vec2-base-960h/` 权重落地
- conda env `flashhead`（py3.10 + torch 2.7.x+cu128 + SageAttention 2.2.0 + flash-attn 2.8.0.post2 + FFmpeg）
- `services/flashhead_worker/` 骨架：常驻 HTTP（127.0.0.1:10099）+ 启动预热 + RIFE/RIFE 旁路（默认关闭）+ JobKV 校验

### 5.0 子步

| 子步 | 内容 | 状态 |
| --- | --- | --- |
| 5.0.a | 权限 / 锚点下载：`huggingface-cli download Soul-AILab/SoulX-FlashHead-1_3B/Model_Lite` + `facebook/wav2vec2-base-960h`（魔搭优先）；写入 `data/models/`；sha256 + 体积校验 | ⬜ |
| 5.0.b | 建 env `flashhead`：`python=3.10` + `torch==2.7.1`+`cu128` + `flash_attn==2.8.0.post2`（wheel 优先）+ `sageattention==2.2.0`（源码）+ `transformers/diffusers`（以官方 requirements.txt 为准，避用 xformers）+ `ffmpeg` | ⬜ |
| 5.0.c | 直接跑官方 `inference_script_single_gpu_lite.sh`：96 FPS / 3 路并发 ≠ 真，但先确认模型装载 / 单卡无 OOM；出现 OOM 回到 5.0.b 调 flag | ⬜ |
| 5.0.d | 与 LiveAct 旧权重（`data/models/LiveAct/`）共存决策：是删是归档，暂未拍板（与 opensource 冗余问题下回合决定） | ⬜ |

### 5.1 服务化与契约

- 把官方 `inference_script_single_gpu_lite.sh` 改成常驻 HTTP 服务：`POST /jobs` = 入参（image、wav、prompt）+ 出参（生成 mp4 路径）
- 复用 LiteAct 服务化思路（见 5.H「服务化封装」可借鉴的方法清单），但 Lite 是单卡流式设计，需要重写 KV/缓冲策略
- 默认参数：`CUDA_VISIBLE_DEVICES=0`、T5 CPU offload、Wav2Vec CPU、`--precision fp4`（如官方支持；否则 `--precision bf16`）、`--block_offload true`
- 合约测试必须有：① 单请求正确出片 ② 同一参考图并发 3 路正确 ③ 模型常驻进程预热在前 ④ 取消不挂死

### 5.2 基准与降级档

- 实测 416×720 24fps 单轮稳态 FPS、首段延迟、P95 出片时长
- Lite 官方目标：单卡 ≈96 FPS / 3 路 ≥25 FPS；本地不达标回到 5.1 调 flag
- 3 路并发场景固定为"标准降级档位"，记录到 `data/benchmarks/`
- 与老 LiveAct 的 5.2 数据对比：不对比相对性能，只确认两条路径有独立、可追溯的基准点（避免胶水）

### 5.3 接入 Provider 替换 Mock

- 当前 `services/liveact_worker/server.py` 是 LiveAct 协议 → 改成 FlashHead 协议；保留 worker.py 改 `from server import *` 即可
- `.env` 变量：`LIVEACT_*` 全部改 `FLASHHEAD_*`；`FLASHHEAD_SERVER_URL=http://127.0.0.1:10099`（**不是** 10098）
- API `/health/flashhead`（替代 `/health/liveact`）+ 自检
- 不预生成笛卡尔积（旧禁令保留）

### 5.4 端到端验收（stage-5-report）

- 真实链路：STT（CPU FunASR/Paraformer）→ LLM（MiniMax）→ TTS（GPU1 Qwen3-TTS）→ FlashHead（GPU0）
- 浏览器页面观察：对话流是否完整分段、播放是否对齐、DEBUG 时延瀑布是否正常
- 验证音画同步（≤100ms），参照 `scripts/e2e_av_sync_check.py`

### 5.5 演示路径（一个真正的演示行）

```bash
make -C /root/YunDollAi speech-up          # FunASR/Paraformer :10095 + Qwen3-TTS :10097（GPU1）
make -C /root/YunDollAi flashhead-up       # FlashHead Lite :10099（GPU0，热启 90–180s）
make -C /root/YunDollAi seed               # 幂等导入默认资产
make -C /root/YunDollAi dev                # API 启动（轮询 10099 /health 至 ready）
cd apps/web && npm run dev -- --host       # web 5173
# 浏览器打开 http://127.0.0.1:5173，注册进入对话
```

## 5.H 废案（LiveAct FP4 反转历史归档，2026-08-01 作废）

完整子步骤：

| 子步 | 内容 | 状态 |
| --- | --- | --- |
| 5.0 | LiveAct 权重 54.7GB + wav2vec + conda env `liveact` | ✅ |
| 5.1 | SageAttention v2.2.0 + lightx2v_kernel（sm_120a）+ flash-attn 2.8.3 wheel + SP 补丁（`LIVEACT_SP_ATTN=SAGE_AUTO`） | ✅ |
| 5.2 | FP4 冒烟（单/双卡）：416×720 24fps，单卡 ≈5.6 FPS@31.7GB（贴顶），双卡 ≈11.7 FPS@25.3GB/卡 | ✅ |
| 5.3 | 全基准矩阵 | ⏩ 降级 |
| 5.4 | 服务化（127.0.0.1:10098 + RIFE×2 进关键路径） | ✅（c78367c） |
| 5.5 | 端到端验收 + browser demo | ✅（2026-08-01 通过，但被 2026-08-01 用户反转） |

服务化封装（仍可借鉴作 FlashHead 服务化起点）：① 每 job 清零 KV cache ② 块边界广播检查点 ③ 仅 rank0 写盘 ④ 输出无声视频（音频由上层 mux）⑤ 同参考图 CLIP/VAE 编码缓存 ⑥ GPU 端归一化到 uint8 ⑦ imageio 直写（绕开 diffusers uint8 回绕）⑧ 出帧数按音频时长定长（避免吞尾/外推）。

## 当前阻塞项（WAITING FOR USER / 外部条件）

| # | 阻塞项 | 影响阶段 | 需要 |
| --- | --- | --- | --- |
| B5 | 域名 + Cloudflare Tunnel Token | 8 | `CLOUDFLARE_TUNNEL_TOKEN`（用户明确暂缓） |
| B6 | **MiniMax API 完整配置**（新，2026-08-01） | 1 / 5 | 验证 key 有效 + 确认 base_url 是否为 OpenAI 兼容 + 选 model 名 + 选默认 temperature/reasoning_effort。当前已收到 key，待验证：base_url 暂用 `https://api.minimaxi.com/v1` 占位；LLM_MODEL / 端点 = 用户拍板后填 .env |

### 已解除

- **B1（LiveAct 代码 LICENSE）✅ 2026-07-31**：仓库私有 + 个人本地研发/学习/Demo；FlashHead 与 LiveAct 同组织同源，许可证属性沿用同一用户拍板（不构成阻塞）。
- **B2（内存/显存/磁盘）✅ 2026-07-31**：服务器扩容双 RTX 5090 + 128GB + 500GB。FlashHead Lite 比 LiveAct 更轻量。
- **B3（Provider 密钥，Kimi 锁定）✅ 2026-07-31，2026-08-01 因换 MiniMax 重置**:Kimi 已走真实链路 10 轮。**2026-08-01 用户拍板换 MiniMax**：旧 Kimi key 与配置项保留作为回退配置（不删除），新链路改接 MiniMax；stage-1-report 暂不重跑，待 5.4 端到端一并复核。
- **B4（授权素材）✅ 2026-07-31**：人物 = `scripts/build_appearance_from_photo.py` + 用户提供照片；声音 = Qwen3-TTS 官方预置音色（Apache-2.0）。

## 下一步

执行新阶段 5 的 **5.0 子步**：下载 FlashHead Lite 权重 + 建 env + 单卡冒烟。5.0.c 通过后开 5.1（服务化）。FlashHead 工作流跑顺后做端到端演示（5.4）。阶段 4 在阶段 5 之后或并行择机。Kimi → MiniMax 的切换（BL6）独立、不依赖阶段 5 推进，但端到端验收应一并做。
