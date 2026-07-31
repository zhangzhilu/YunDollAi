# 实施计划 — 当前阶段、完成项、阻塞项、下一步

> 每阶段完成后更新本文件并输出 `docs/stages/stage-N-report.md`。最后更新：2026-07-31。

## 阶段总览

| 阶段 | 主题 | 状态 | 报告 |
| --- | --- | --- | --- |
| 0 | 硬件、版本与授权锁定 | ✅ 完成（含 1 项许可证阻塞上报） | [stage-0-report](stages/stage-0-report.md) |
| 1 | 语音基础链路 | ✅ 完成（真实 Provider 验收通过：10 轮连续 Kimi 对话 + 端到端真实语音轮次） | [stage-1-report](stages/stage-1-report.md) |
| 2 | 默认角色与资产目录 | ✅ 完成（合成占位已替换：照片形象 + Qwen3-TTS 真实音色） | [stage-2-report](stages/stage-2-report.md) |
| 3 | 网页与选择业务 | ✅ 完成（真机麦克风待 HTTPS 实测；对话页已按 界面.png 沉浸式改版） | [stage-3-report](stages/stage-3-report.md) |
| 4 | 自定义照片与声音 | ⬜ 未开始（自定义声音克隆：OmniVoice 与 Qwen3-TTS-Base 试听对比后选型） | — |
| 5 | LiveAct FP4 接入与基准（**双卡 RTX 5090**，2026-07-31 扩容） | 🔄 进行中（FP4 路线；2026-07-31 定稿**双卡共存 + RIFE×2**，跳过全矩阵直奔演示） | — |
| 6 | 状态素材与短句媒体 | ⬜ 未开始 | — |
| 7 | 完整状态机 | ⬜ 未开始 | — |
| 8 | 公网发布 | ⬜ 未开始 | — |
| 9 | 实验优化（RIFE 插帧；FP4 已提前并入阶段 5） | ⬜ 未开始 | — |

> 注：阶段 0 上报的 1 项许可证阻塞（B1）已于 2026-07-31 由用户拍板解除，见「已解除」。

### 阶段 5 子步骤（2026-07-31 定）

| 子步 | 内容 | 状态 |
| --- | --- | --- |
| 5.0 | 权重下载（魔搭 54.7GB 全量校验通过 + wav2vec）+ conda env `liveact`（py3.10 + torch 2.8.0+cu128 + vllm 0.11.0 + LightVAE + SoX） | ✅ |
| 5.1 | 编译 SageAttention v2.2.0 + lightx2v_kernel（sm_120a）+ flash-attn 2.8.3 wheel + 卸载 xformers + SP 补丁（`LIVEACT_SP_ATTN`）——坑全记在 LOCKS.md「FP4 编译要点 / 运行时依赖修正」 | ✅ 2026-07-31 |
| 5.2 | FP4 冒烟（单卡 + 双卡）：416×720 24fps 出片成功，实测下表 | ✅ 2026-07-31 |
| 5.3 | 基准矩阵（单卡/双卡 × FP4/FP8 × offload 档位 × fps 24/16）——**2026-07-31 用户拍板跳过**，生产配置直接定稿（见下），矩阵降级为演示后优化项 | ⏩ 降级 |
| 5.4 | 服务化（127.0.0.1 端口模式）接入 provider 接口替换 mock | ✅ 2026-07-31 |
| 5.5 | 端到端真实对话验收 + stage-5-report | ⬜ |

**5.2 实测（2026-07-31，6 秒音频冒烟，稳态剔除 torch.compile 预热）：**

| 配置 | 稳态耗时/1.33s 块 | 吞吐 | 显存峰值 |
| --- | --- | --- | --- |
| 单卡 FP4 + fp8_kv + t5_cpu + block_offload | 5.6–5.8s | ≈5.6 FPS | 31.7GB（贴顶，危险） |
| **双卡 FP4 + bf16_kv + t5_cpu + block_offload + SAGE_AUTO** | **2.7–2.8s** | **≈11.7 FPS** | 25.3GB/卡（充裕） |

- 双卡序列并行对半分 KV cache，bf16 KV 也放得下；`--fp8_kv_cache` 与 SP 不兼容（上游 dtype 缺陷），双卡勿用。
- 单卡不放 offload 直接 OOM（29.9GB 已分配仍缺 640MiB）；双卡是主路径，单卡仅降级备用。
- 11.7 FPS ≈ 半实时（24fps 的一半）：非实时出片设计不变；RIFE ×2 可补到 ~23 FPS，是否进关键路径由 5.3 决定。
- torch.compile 预热显著（首块 90–127s），服务化必须常驻进程 + 启动预热，禁止按请求冷启动。

**生产配置定稿（2026-07-31 用户拍板）= 双卡共存 + RIFE×2 进关键路径**：

- LiveAct 双卡 SP 出片：`--fp4_gemm --t5_cpu --block_offload` + bf16 KV + `LIVEACT_SP_ATTN=SAGE_AUTO`，25.3GB/卡。
- ASR+TTS 常驻 9.7GB 分摊两卡剩余显存（~6GB/卡）。
- RIFE×2 进关键路径：生成端降档 fps（12 或 16，服务化时实测定档）→ 插回 24fps 播放，有效出片 ≈23 FPS 接近实时。
- 降级预案：若干扰实测发现语音被挤，切"语音钉 GPU1 + 出片钉 GPU0 单卡"（≈11 FPS 半实时）。

性能预期（官方数据）：单卡 5090 FP8 ≈ 6 FPS，双 H100 ≈ 20 FPS。对话流按分段生成 + 前端排队播放设计（已支持），RIFE×2 已拍板进关键路径（见上）。

**5.4 实测（2026-07-31，c78367c，fps=12 + RIFE×2 定稿配置）：**

| 指标 | 实测 |
| --- | --- |
| 稳态块耗时（2.67s 视频/块） | 2.6–2.7s（有效出片 ≈23 FPS 近实时） |
| RIFE×2（6s 段，75→149 帧） | 1.4–2.0s |
| uint8 导出（169 帧） | 2.6s（GPU 归一化后；修复前 CPU 单线程 bf16 ~30s） |
| 预热（含 torch.compile，缓存热） | 154s（冷 248s） |
| 取消 | 块边界生效，双 rank 同步退出无 NCCL 挂死 |
| 双卡共存显存 | GPU0=LiveAct+ASR 28.3GB / GPU1=LiveAct+TTS 27.8GB（32GB 卡） |
| API 全链路健康 | `/api/v1/health` 全 ready（precision=fp4, mock=false） |

## 当前阻塞项（WAITING FOR USER / 外部条件）

| # | 阻塞项 | 影响阶段 | 需要 |
| --- | --- | --- | --- |
| B5 | 缺少域名与 Cloudflare Tunnel 凭据 | 8 | 提供域名与 `CLOUDFLARE_TUNNEL_TOKEN`（用户明确暂缓） |

### 已解除

- **B1（LiveAct 代码 LICENSE）✅ 2026-07-31 用户拍板解除**：仓库为**私有**，用途限定个人本地研发、学习、性能测试与个人 Demo，不公开分发、不商用——缺失的 LICENSE 不构成阻塞，可继续部署 SoulX-LiveAct（无需购买 License / License Key / 联网激活）。若未来转为公开发布再复核（issue [#13](https://github.com/Soul-AILab/SoulX-LiveAct/issues/13) 官方仍未回复，仓库根目录仍无 LICENSE 文件）。

- **B2（内存/显存/磁盘）✅ 2026-07-31**：服务器扩容至 128GB 内存 + 双 RTX 5090（32GB×2）+ 500GB 磁盘。T5 CPU  offload、blocks CPU offload 内存占用无压力；双卡 bf16 KV 峰值 25.3GB/卡。

- **B3（Provider 密钥）✅ 2026-07-31**：LLM 接 Kimi（kimi-k3，`reasoning_effort=low` 适配推理模型，真实链路首 token 2.78s）；STT/TTS 本地化 —— Qwen3-ASR-1.7B（:10096，transformers 后端）+ Qwen3-TTS-12Hz-1.7B-CustomVoice（:10097，9 预置音色），独立双 conda env（yundoll-asr / yundoll-tts，两包钉死不同 transformers 版本无法共存），双模型常驻 VRAM 9.7GB。`make speech-up` 启动。
- **B4（授权素材）✅ 2026-07-31**：人物 = 用户提供照片 test01.png（`scripts/build_appearance_from_photo.py` 构建资产包，default_01 + 预置 test01）；声音 = Qwen3-TTS 官方预置音色 Serena（默认）/ Vivian（备用），试听文件为真实合成音（Apache-2.0 模型，授权链清晰）。

## 下一步

执行阶段 5 子步骤 **5.5（端到端验收 = 演示）**：5.4 服务化已完成（2026-07-31，c78367c）——LiveAct 常驻进程 + 启动预热 + 127.0.0.1:10098 + RIFE×2 管线（fps12→24）均已落地并替换 mock provider，双卡共存实测健康。下一步浏览器端到端真实出片演示：用户语音 → ASR → Kimi → TTS → LiveAct 真实分段出片 → 播放，观察 DEBUG 时延瀑布与音画同步；演示后迭代优化（补基准矩阵、offload 档位、RIFE 档位、干扰实测），过程中每步与用户对齐防跑偏。演示路径：`make speech-up && make liveact-up && make seed && make dev` + `cd apps/web && npm run dev -- --host` → http://127.0.0.1:5173（等 liveact /health ready 后再开 API）。阶段 4（自定义照片与声音）在阶段 5 之后或并行择机：声音克隆候选 = OmniVoice（0.8B，情感标签 [laughter]/[sigh] 等 + 3–10 秒零样本克隆，Apache-2.0，注意 vllm-omni bug #3954 会念出标签文本，须用官方仓库）vs Qwen3-TTS-Base，试听对比后选型；LiveAct 出片固定 416×720 竖版（官方规格），自定义照片管线设计接受此前提。

真实链路演示（全 Provider 就绪）：`make speech-up && make seed && make dev` + `cd apps/web && npm run dev`，浏览器打开 http://127.0.0.1:5173 注册即达对话页，可走完整语音对话（STT→Kimi→TTS→mock LiveAct 出片）。
