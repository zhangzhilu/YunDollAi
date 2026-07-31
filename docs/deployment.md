# 部署文档 — Ubuntu / Docker / systemd / Caddy / Cloudflare Tunnel

> 对应《数字人女友项目V1.0》§13。RTX 5090 PC 既是开发机也是演示服务器。

## 1. 环境隔离

```text
conda env: yundoll     → api / orchestrator / media / image_pipeline（Python 3.12）
conda env: yundoll-asr → Qwen3-ASR-1.7B STT 微服务（127.0.0.1:10096，transformers==4.57.6）
conda env: yundoll-tts → Qwen3-TTS-12Hz-1.7B-CustomVoice 微服务（127.0.0.1:10097，transformers==4.57.3）
conda env: liveact     → SoulX-LiveAct（Python 3.10，官方锁定 requirements）
Docker Compose       → web / api / redis / caddy
```

> ASR/TTS 必须分属两个 env：qwen-asr 与 qwen-tts 分别钉死 transformers==4.57.6 / ==4.57.3，无法共存。

## 2. 启动顺序（开机自启）

```text
Ubuntu 启动
  → docker compose up -d（redis + api + web + caddy）
  → systemd: yundoll-asr.service + yundoll-tts.service（阶段8 落地，开发期用 `make speech-up`）
  → systemd: yundoll-liveact.service（加载模型 → 固定素材预热）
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
make speech-up               # Qwen3-ASR :10096 + Qwen3-TTS :10097（日志在 data/logs/）
make seed && make dev          # api :8000
cd apps/web && npm run dev     # web :5173（代理 /api 与 /ws 到 8000）
```
