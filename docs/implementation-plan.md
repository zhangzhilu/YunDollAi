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
| 5 | LiveAct FP4 接入与基准（单卡 RTX 5090） | 🔄 进行中（2026-07-31 用户拍板改走 FP4 路线，替代原"官方 FP8 基准"） | — |
| 6 | 状态素材与短句媒体 | ⬜ 未开始 | — |
| 7 | 完整状态机 | ⬜ 未开始 | — |
| 8 | 公网发布 | ⬜ 未开始 | — |
| 9 | 实验优化（RIFE 插帧；FP4 已提前并入阶段 5） | ⬜ 未开始 | — |

### 阶段 5 子步骤（2026-07-31 定）

| 子步 | 内容 | 状态 |
| --- | --- | --- |
| 5.0 | 权重下载（魔搭 54.7GB 全量校验通过 + wav2vec）+ conda env `liveact`（py3.10 + torch 2.8.0+cu128 + vllm 0.11.0 + LightVAE + SoX） | ✅ |
| 5.1 | 编译 SageAttention v2.2.0 + lightx2v_kernel（CMake 已硬编码 sm_120a，勿用网上笔记的 90a） | 🔄 |
| 5.2 | 单卡 FP4 冒烟：`--size 416*720 --fp4_gemm --fp8_kv_cache`，记录 FPS/显存/内存 | ⬜ |
| 5.3 | 基准矩阵（fps 24/16 × offload 档位 × FP4/FP8）→ 定吞吐与 RIFE 决策 | ⬜ |
| 5.4 | 服务化（127.0.0.1 端口模式）接入 provider 接口替换 mock | ⬜ |
| 5.5 | 端到端真实对话验收 + stage-5-report | ⬜ |

性能预期（官方数据）：单卡 5090 FP8 ≈ 6 FPS，双 H100 ≈ 20 FPS；单卡 FP4 无官方数据——按"非实时出片"设计对话流（分段生成 + 前端排队播放已支持），RIFE 插帧视 5.3 结果决定是否进关键路径。

## 当前阻塞项（WAITING FOR USER / 外部条件）

| # | 阻塞项 | 影响阶段 | 需要 |
| --- | --- | --- | --- |
| B1 | SoulX-LiveAct 代码仓库无 LICENSE 文件（锁定 Commit `ac8579b`）；**权重 HF 卡片已核实 Apache-2.0** | 8（对外演示） | 官方回复 issue [#13](https://github.com/Soul-AILab/SoulX-LiveAct/issues/13)（2026-07-29 已追问，未回） |
| B2 | ~~内存 64GB < 128GB~~（FP4 路线权重减半，64GB 可行性在 5.2/5.3 实测）；磁盘已扩至 500GB | 5 | 5.2 冒烟实测验证 |
| B5 | 缺少域名与 Cloudflare Tunnel 凭据 | 8 | 提供域名与 `CLOUDFLARE_TUNNEL_TOKEN`（用户明确暂缓） |

### 已解除

- **B3（Provider 密钥）✅ 2026-07-31**：LLM 接 Kimi（kimi-k3，`reasoning_effort=low` 适配推理模型，真实链路首 token 2.78s）；STT/TTS 本地化 —— Qwen3-ASR-1.7B（:10096，transformers 后端）+ Qwen3-TTS-12Hz-1.7B-CustomVoice（:10097，9 预置音色），独立双 conda env（yundoll-asr / yundoll-tts，两包钉死不同 transformers 版本无法共存），双模型常驻 VRAM 9.7GB。`make speech-up` 启动。
- **B4（授权素材）✅ 2026-07-31**：人物 = 用户提供照片 test01.png（`scripts/build_appearance_from_photo.py` 构建资产包，default_01 + 预置 test01）；声音 = Qwen3-TTS 官方预置音色 Serena（默认）/ Vivian（备用），试听文件为真实合成音（Apache-2.0 模型，授权链清晰）。

## 下一步

执行阶段 5 子步骤 5.1–5.5（见上表）。阶段 4（自定义照片与声音）在阶段 5 之后或并行择机：声音克隆候选 = OmniVoice（0.8B，情感标签 [laughter]/[sigh] 等 + 3–10 秒零样本克隆，Apache-2.0，注意 vllm-omni bug #3954 会念出标签文本，须用官方仓库）vs Qwen3-TTS-Base，试听对比后选型；LiveAct 出片固定 416×720 竖版（官方规格），自定义照片管线设计接受此前提。

真实链路演示（全 Provider 就绪）：`make speech-up && make seed && make dev` + `cd apps/web && npm run dev`，浏览器打开 http://127.0.0.1:5173 注册即达对话页，可走完整语音对话（STT→Kimi→TTS→mock LiveAct 出片）。
