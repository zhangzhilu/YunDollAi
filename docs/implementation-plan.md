# 实施计划 — 当前阶段、完成项、阻塞项、下一步

> 每阶段完成后更新本文件并输出 `docs/stages/stage-N-report.md`。最后更新：2026-07-31。

## 阶段总览

| 阶段 | 主题 | 状态 | 报告 |
| --- | --- | --- | --- |
| 0 | 硬件、版本与授权锁定 | ✅ 完成（含 1 项许可证阻塞上报） | [stage-0-report](stages/stage-0-report.md) |
| 1 | 语音基础链路 | ✅ 完成（真实 Provider 验收通过：10 轮连续 Kimi 对话 + 端到端真实语音轮次） | [stage-1-report](stages/stage-1-report.md) |
| 2 | 默认角色与资产目录 | ✅ 完成（合成占位已替换：照片形象 + Qwen3-TTS 真实音色） | [stage-2-report](stages/stage-2-report.md) |
| 3 | 网页与选择业务 | ✅ 完成（真机麦克风待 HTTPS 实测；对话页已按 界面.png 沉浸式改版） | [stage-3-report](stages/stage-3-report.md) |
| 4 | 自定义照片与声音 | ⬜ 未开始（自定义声音克隆需再部署 Qwen3-TTS-Base 模型） | — |
| 5 | LiveAct 官方 FP8 基准 | ⬜ 未开始 | — |
| 6 | 状态素材与短句媒体 | ⬜ 未开始 | — |
| 7 | 完整状态机 | ⬜ 未开始 | — |
| 8 | 公网发布 | ⬜ 未开始 | — |
| 9 | 实验优化（FP4/RIFE Flag） | ⬜ 未开始 | — |

## 当前阻塞项（WAITING FOR USER / 外部条件）

| # | 阻塞项 | 影响阶段 | 需要 |
| --- | --- | --- | --- |
| B1 | SoulX-LiveAct 代码仓库无 LICENSE 文件（锁定 Commit `ac8579b`），模型权重协议待核验 | 5、8（对外演示） | 确认授权条款或取得作者许可，更新 `third_party/LOCKS.md` |
| B2 | 服务器内存 64GB < 方案最低 128GB；磁盘 100GB < 建议 1TB | 5 | 扩容内存/模型盘，或接受基准失败风险 |
| B5 | 缺少域名与 Cloudflare Tunnel 凭据 | 8 | 提供域名与 `CLOUDFLARE_TUNNEL_TOKEN`（用户明确暂缓） |

### 已解除

- **B3（Provider 密钥）✅ 2026-07-31**：LLM 接 Kimi（kimi-k3，`reasoning_effort=low` 适配推理模型，真实链路首 token 2.78s）；STT/TTS 本地化 —— Qwen3-ASR-1.7B（:10096，transformers 后端）+ Qwen3-TTS-12Hz-1.7B-CustomVoice（:10097，9 预置音色），独立双 conda env（yundoll-asr / yundoll-tts，两包钉死不同 transformers 版本无法共存），双模型常驻 VRAM 9.7GB。`make speech-up` 启动。
- **B4（授权素材）✅ 2026-07-31**：人物 = 用户提供照片 test01.png（`scripts/build_appearance_from_photo.py` 构建资产包，default_01 + 预置 test01）；声音 = Qwen3-TTS 官方预置音色 Serena（默认）/ Vivian（备用），试听文件为真实合成音（Apache-2.0 模型，授权链清晰）。

## 下一步

按阶段顺序执行阶段 4（自定义照片与声音）。注意：声音克隆需部署 Qwen3-TTS-12Hz-1.7B-Base 模型（3 秒音频克隆，`generate_voice_clone` API 已确认）；阶段 4 门禁要求不合格输入结构化错误、失败不影响当前角色、删除先切默认。

真实链路演示（全 Provider 就绪）：`make speech-up && make seed && make dev` + `cd apps/web && npm run dev`，浏览器打开 http://127.0.0.1:5173 注册即达对话页，可走完整语音对话（STT→Kimi→TTS→mock LiveAct 出片）。
