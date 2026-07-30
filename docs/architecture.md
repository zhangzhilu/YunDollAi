# 架构文档 — YunDollAi

> 对应《数字人女友项目V1.0》§3。本文描述逻辑架构、服务职责、资产状态机与数据流。

## 1. 逻辑架构

```text
任意设备浏览器
┌────────────────────────────────────────────┐
│ 登录 / 默认即用 / 人物库 / 声音库 / 自定义创建 │
│ 麦克风 / 字幕 / 双播放器 / 打断              │
└──────────────────┬─────────────────────────┘
                   │ HTTPS + WSS
                   ▼
RTX 5090 Ubuntu PC
┌────────────────────────────────────────────┐
│ Web Frontend + Auth + WebSocket Gateway    │  services/api + apps/web
│ Asset Catalog / Character Profile          │  services/api/catalog + profiles
│ Speech Pipeline: VAD→STT→LLM→Segmenter     │  services/speech
│ Voice Service: Preset/Design/Clone/TTS     │  services/voice
│ Avatar Orchestrator: State/Cancel/GPU Lock │  services/orchestrator
│ SoulX-LiveAct Worker                       │  services/liveact_worker（独立进程）
│ Media Service: FFmpeg/ffprobe/Cache        │  services/media
│ Redis + SQLite + Caddy + cloudflared       │  infra/
└────────────────────────────────────────────┘
```

## 2. 进程边界（不可变约束）

| 进程 | 运行方式 | 崩溃隔离 |
| --- | --- | --- |
| api（含 catalog/voice/orchestrator 模块） | Docker / uvicorn | 崩溃自动重启，不影响 Worker |
| liveact-worker | systemd + 独立 conda env (python 3.10) | 模型环境独立，API 崩溃不损坏 |
| speech-worker | systemd + conda env (speech) | 独立 |
| redis / caddy / web | Docker | 不暴露公网（除 caddy 443） |

Redis 只传控制事件、状态与文件路径；**禁止传 PCM/视频帧/大文件**。

## 3. 资产状态机

人物资产：`DRAFT → VALIDATING → NORMALIZING → PROVISIONING → PREVIEW_READY → READY → DISABLED/UNPUBLISHED → DELETE_PENDING → DELETED`，任意处理步失败 → `FAILED`（可重试或删除）。

声音资产：`DRAFT → VALIDATING → PROCESSING → PREVIEW_READY → READY → DISABLED/UNPUBLISHED → DELETE_PENDING → DELETED`，失败 → `FAILED`。

门禁规则：
- 系统默认资产必须 `READY + is_default=true`，全系统唯一（事务保证）。
- 系统预置资产必须 `READY + PUBLISHED` 才出现在用户目录。
- 用户私有资产必须 `READY + owner_id=current_user` 才能选择。
- `UNPUBLISHED` 不出现在新选择列表，已有会话快照可继续完成。

## 4. 会话与取消数据流

```text
POST /sessions
  → 校验 profile 资产 READY → 复制 session_asset_snapshot（不可变）
  → WS 连接 /ws/v1/sessions/{id}
  → 浏览器 PCM(16kHz int16 mono, 20-40ms/块)
  → VAD speech_started/stopped
  → STT partial/final → LLM 流式 token → SentenceSegmenter 短句
  → EmotionPlanner → TTS(会话快照声音) → WAV 落盘
  → Orchestrator 提交 LiveAct(reference_image 来自快照, 同一 WAV)
  → 无声 MP4 → FFmpeg 合成(PTS=0) → ffprobe 校验(≤100ms)
  → response.video.ready {generation_id, url}
  → 浏览器 Player B 预加载 canplay → 切换播放
```

取消：任何消息发送前校验 `generation_id == session.active_generation_id`，不等则丢弃并清理媒体。

## 5. 前端状态机

`OFFLINE → WARMING_UP → IDLE → LISTENING → ACKNOWLEDGING → PREPARING → READY → SPEAKING → IDLE`；`SPEAKING → INTERRUPTED → LISTENING`；任意状态 → `ERROR → IDLE`。

双播放器：Player A 循环状态素材（idle/listening/acknowledging/preparing/error_fallback）；Player B 仅播放本轮动态回答 MP4，canplay 后 80-120ms 淡化切换，ended 切回 A 并释放 URL。

## 6. 关键指标与校验

- 音画时长差 ≤100ms（ffprobe 自动校验，失败不进入 ready）。
- GPU 活跃生成任务 ≤1（Redis 锁）。
- 延迟指标：vad_end / stt_final / llm_first_token / first_segment / tts / liveact / mux / validate / client_canplay / interrupt_stop，全部写入 `generation_jobs.metrics`。
