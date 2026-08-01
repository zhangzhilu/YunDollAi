# 部署文档 — Ubuntu / Docker / systemd / Caddy / Cloudflare Tunnel

> 对应《数字人女友项目V1.0》§13。RTX 5090 PC 既是开发机也是演示服务器。

## 1. 环境隔离（2026-08-01 重置）

```text
conda env: yundoll           → api / orchestrator / media / image_pipeline（Python 3.12）
conda env: yundoll-funasr    → FunASR Paraformer STT（CPU 推理，127.0.0.1:10095）
conda env: yundoll-tts       → Qwen3-TTS-12Hz-1.7B-CustomVoice 微服务（127.0.0.1:10097，GPU1，transformers==4.57.3）
conda env: flashhead         → SoulX-FlashHead Lite（Python 3.10，torch==2.7.1+cu128；GPU0 单卡独占）
Docker Compose             → web / api / redis / caddy
```

> 取代 2026-07-31 的 yundoll-asr：旧 Qwen3-ASR（transformers 4.57.6）改走 FunASR/Paraformer（funasr pip 包，CPU 推理）；yundoll-asr env 退役，权重以 .tar.zst 归档，保留 30 天回退窗口。
> yundoll-tts 不变；flashhead 取代 liveact env。

## 2. 启动顺序（开机自启）

```text
Ubuntu 启动
  → docker compose up -d（redis + api + web + caddy）
  → systemd: yundoll-funasr.service + yundoll-tts.service（阶段8 落地，开发期用 `make speech-up`）
  → systemd: yundoll-flashhead.service（加载模型 → 固定素材预热；GPU0 单卡）
  → /api/v1/health 返回 ready
  → 网页允许开始会话
```

systemd 单元见 `infra/systemd/`。Worker 崩溃由 systemd 自动重启并重新预热，期间健康状态为 `WARMING_UP`。

## 3. 公网访问

```text
Internet → Cloudflare DNS/WAF → Cloudflare Tunnel（仅出站）
  → Caddy 反向代理（Tunnel 内部 HTTP；局域网直连可 HTTPS）
  → web / api / WSS / media
```

- cloudflared 配置：`infra/cloudflare/config.yml`，Token 从 `CLOUDFLARE_TUNNEL_TOKEN` 读取。
- Caddyfile：`infra/caddy/Caddyfile`（`/api` → api:8000，`/ws` → api:8000，`/media` → api:8000，其余 → web）。

## 4. 公网暴露面

| 允许 | 禁止 |
| --- | --- |
| HTTPS 网页、REST API、WSS、鉴权媒体 URL | Redis、SQLite、LiveAct Worker、Gradio、模型目录、Docker Socket、内部调试端口 |

## 5. 安全基线

- 密码 Argon2 哈希；JWT 短期 access + refresh。
- API 密钥只在服务器环境变量；上传文件真实 MIME + 重编码；媒体 URL 绑定会话/用户 + 过期。
- 声音克隆：授权 + 挑战句 + 审计 + 一键删除（含 Provider 远端）。
- 单活跃会话 + 请求限流，防止 GPU 被恶意占满。

## 6. 开发模式（无 Docker）

```bash
redis-server --daemonize yes
make speech-up                  # FunASR Paraformer :10095（CPU） + Qwen3-TTS :10097（GPU1）
make flashhead-up              # FlashHead Lite :10099（GPU0，预热 2-3 分钟）
make seed && make dev            # api :8000（启动时轮询 10099 /health 至 ready）
cd apps/web && npm run dev -- --host    # web :5173（必须 --host 才绑 0.0.0.0）
```

> 演示路径：speech-up → flashhead-up → **等 `:10099/health` ready** → seed → dev → vite。
> LiveAct 旧 `liveact-up/down` 在 Makefile 保留为 deprecated（绑 :10098），仅在对照基准时使用，不进生产路径。
