# YunDollAi — RTX 5090 单机 SoulX-FlashHead Lite 数字女友系统

单引擎 FlashHead Lite · 默认角色即用 · 预置形象/声音可选 · 自定义照片/克隆声音 · 音画同步 · 网页统一访问

> 本仓库依据《数字人女友项目V1.0》工程实施方案开发。所有阶段门禁、测试报告与实现约束见 `AGENTS.md` 与 `docs/`。
> **2026-08-01 拍板**：LiveAct 反转回 FlashHead Lite；详见 `docs/implementation-plan.md` 阶段 5、5.H 节。

## 产品形态

任意设备通过 HTTPS 网页登录；默认角色可直接使用，也可选择预置形象/声音或创建私有自定义角色。实时语音输入 + 即时反馈动画 + 短句准实时生成 + 完整音画同步播放。

- **数字人引擎**：SoulX-FlashHead Lite（GPU0 单卡独占；T5/Wav2Vec CPU offload；FP4 量化待 5.2 实测）
- **实时策略**：实时语音 + VAD(STT)/LLM 流式生成 → TTS 短句 → FlashHead Lite 流式出片 → 前端按段播放
- **资产模型**：SYSTEM_DEFAULT / SYSTEM_PRESET / USER_OWNED 三层，人物与声音独立资产，由 CharacterProfile 组合

## 快速开始（开发）

```bash
# 1. 系统依赖：ffmpeg / ffprobe / sox / redis-server
make doctor              # 阶段0 环境检查（GPU/内存/磁盘/依赖）

# 2. Python 环境（conda env: yundoll, Python 3.12）
conda create -n yundoll python=3.12 -y
conda activate yundoll
pip install -e ".[dev]"

# 3. 配置
cp .env.example .env     # 填入 LLM/TTS Provider 密钥

# 4. 初始化数据库并导入默认资产（幂等）
make seed

# 5. 启动开发服务
make dev                 # api(8000) + web(5173)

# 6. 测试
make test                # 单元 + 集成测试
```

前端开发依赖 Node.js ≥ 18：`cd apps/web && npm install && npm run dev`。

## 目录结构

| 路径 | 说明 |
| --- | --- |
| `apps/web` | React + TypeScript + Vite 用户端（双播放器、AudioWorklet、WSS） |
| `apps/admin` | 管理页（资产导入/发布/下架/默认设置/验收报告） |
| `services/api` | FastAPI：auth / catalog / profiles / appearances / voices / sessions / health / admin |
| `services/speech` | VAD → STT（FunASR/Paraformer, CPU）→ 流式 LLM（MiniMax）→ 短句分段 → 情绪规划 |
| `services/voice` | TTS Provider 抽象（Qwen3-TTS @ GPU1）、试听、克隆、设计、删除 |
| `services/orchestrator` | 会话快照、状态机、GPU 锁、generation_id 取消、资产回退 |
| `services/flashhead_worker` | SoulX-FlashHead Lite 模型常驻 Worker（独立进程/环境；GPU0 单卡） |
| `services/liveact_worker` | （2026-08-01 归档）SoulX-LiveAct 反向对照 Worker，仅供基准参考 |
| `services/image_pipeline` | 照片上传安全、检测、标准化、Provisioning |
| `services/media` | FFmpeg 合成、ffprobe 校验、预览缓存、媒体存储 |
| `packages/*` | contracts / config / database / logging / metrics / asset_manifest 共享包 |
| `seeds` | 默认/预置资产 Seed 清单 |
| `third_party` | 锁定 Commit 的官方仓库（见 `third_party/LOCKS.md`） |
| `infra` | docker-compose / Caddy / cloudflared / systemd |
| `tests` | unit / integration / e2e / media_sync / assets / benchmark |
| `docs` | 架构、业务规则、实施计划、API、部署、资产制作、声音克隆政策、基准、排障 |

## 文档索引

- [AGENTS.md](AGENTS.md) — 编码 Agent 固定约束与阶段门禁
- [docs/architecture.md](docs/architecture.md) — 架构、资产模型、状态机、数据流
- [docs/business-rules.md](docs/business-rules.md) — 默认/预置/自定义、激活、删除、回退规则
- [docs/implementation-plan.md](docs/implementation-plan.md) — 当前阶段、完成项、阻塞项
- [docs/api.md](docs/api.md) — REST 与 WebSocket 契约
- [docs/deployment.md](docs/deployment.md) — Ubuntu / Docker / systemd / Caddy / Tunnel
- [docs/asset-authoring.md](docs/asset-authoring.md) — 默认与预置资产制作、授权、发布
- [docs/voice-cloning-policy.md](docs/voice-cloning-policy.md) — 声音克隆授权与禁止用途
- [docs/benchmarking.md](docs/benchmarking.md) — FP8/FP4、延迟、显存、媒体同步基准
- [docs/troubleshooting.md](docs/troubleshooting.md) — CUDA / 模型 / FFmpeg / 网络故障
- [docs/stages/](docs/stages/) — 各阶段测试报告

## 许可证与素材授权

第三方仓库许可证与 Commit SHA 见 `third_party/LOCKS.md`。默认/预置人物与声音素材的来源、授权与校验记录见 `seeds/manifests/` 与 `docs/asset-authoring.md`。**未获授权的人物照片与声音不得导入系统。**
