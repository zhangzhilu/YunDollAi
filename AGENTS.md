# AGENTS.md — 编码 Agent 固定约束与阶段门禁

> 本文件与《数字人女友项目V1.0.md》一起交给编码 Agent。任何实现不得违反本文件的不可变约束。

## 不可变架构约束

1. **音画唯一入口**：浏览器不得直接消费 TTS 输出。TTS WAV 必须先进入 Avatar Orchestrator，完成 LiveAct 与媒体校验后才能交给浏览器播放。
2. **默认资产唯一**：系统必须始终存在且仅存在一个 READY 的系统默认人物和默认声音；设置新默认必须在单个数据库事务中完成。
3. **会话快照不可变**：创建会话时生成 `session_asset_snapshot`；当前会话不响应角色设置变更，修改只写 `pending_profile`，下一会话应用。
4. **Redis 只传控制**：Redis 只传控制事件、状态和文件路径，禁止传 PCM、视频帧或大文件。
5. **LiveAct Worker 独立进程**：API 进程崩溃不能导致模型环境损坏；单 GPU 只允许一个活跃生成任务。
6. **实验特性隔离**：FP4、低帧率、RIFE、VOICE_DESIGN 必须通过 Feature Flag 隔离，默认关闭。
7. **Provider 抽象**：LLM/STT/TTS 全部通过 Provider 接口；密钥只从环境变量读取；业务层不得调用 Provider 未声明的 capabilities。
8. **资产授权留痕**：所有默认/预置素材必须有来源、授权、版本和校验记录；克隆声音必须有授权声明 + 挑战句 + 审计。
9. **默认资产门禁**：默认资产损坏时健康检查必须失败（`degraded/not_ready`），不允许静默展示空白页。
10. **取消模型**：所有异步任务携带 `session_id` / `turn_id` / `generation_id`；发送任何结果前必须校验 `generation_id`，过期结果立即丢弃并清理。

## 明确禁止

- 伪造测试结果、假媒体、假模型输出、硬编码成功状态。
- 跳过阶段门禁或使用"临时绕过"掩盖失败。
- TTS 声音在视频就绪前提前播放。
- 并发运行多个 LiveAct 任务。
- 在活跃会话中热切换人物/声音。
- 为所有人物 × 声音组合预生成笛卡尔积视频。
- 未通过官方精度基准（FP8 / FP4 等）前启用降精度；未经验证降低 FlashHead 档位。
- 使用未经授权的第三方声音克隆 / 商用翻唱；商用必须取得对应授权。
- LiveKit（MVP）、FlashHead-LiveAct（原被替代方案，阶段 5.5 已废弃）。
- 克隆未获授权的第三方声音。

## 技术栈（锁定）

| 层 | 技术 |
| --- | --- |
| 前端 | React 18 + TypeScript + Vite + AudioWorklet + 原生 WebSocket + 双 HTMLVideoElement |
| 后端 | FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic + SQLite + Redis + JWT + Argon2 |
| 语音 | Silero VAD、STT Provider（FunASR Paraformer，CPU）、OpenAI 兼容流式 LLM、TTS Provider（Qwen3-TTS @ GPU1） |
| 数字人 | **SoulX-FlashHead Lite**（单卡 GPU0 FP4 + SageAttention；T5/Wav2Vec CPU offload；flash-attn 2.8.x；2026-08-01 用户拍板从 LiveAct 反转，本轮总决策） |
| 媒体 | FFmpeg + ffprobe，MP4 / H.264 / AAC 192k / 48kHz / 24fps |
| 部署 | Docker Compose（web/api/redis/caddy）+ systemd（speech/flashhead worker）+ Cloudflare Tunnel |

## 分阶段门禁

| 阶段 | 主题 | 必须通过的门禁 |
| --- | --- | --- |
| 0 | 硬件/版本/授权锁定 | nvidia-smi 正常；`third_party/LOCKS.md` 完成 |
| 1 | 语音基础链路 | 分段器/VAD/STT/LLM 单元测试通过；10 轮连续对话（有密钥后） |
| 2 | 默认角色与资产目录 | 空库 Seed 可直接对话；Seed 幂等；默认唯一；文件缺失健康检查失败 |
| 3 | 网页与选择业务 | 桌面/手机麦克风；原子选择回滚；活跃会话写 pending |
| 4 | 自定义照片与声音 | 不合格输入结构化错误；失败不影响当前角色；删除先切默认 |
| 5 | FlashHead Lite 服务化与基准 | 无 OOM/CUDA 错误；30 分钟稳定；GPU0 单卡独占；真实 FPS / 首段延迟 |
| 6 | 状态素材与短句媒体 | 同一 WAV 驱动与播放；音画差 ≤100ms（ffprobe 自动校验） |
| 7 | 完整状态机 | 停话即反馈；旧 generation_id 永不播放；资产故障回退默认 |
| 8 | 公网发布 | 外部手机/电脑登录、选择角色并完整对话 |
| 9 | 实验优化 | 不破坏 FlashHead Lite 稳定基准；独立基准与回退 |

每阶段必须：输出 `docs/stages/stage-N-report.md`（模板见下）、更新 `docs/implementation-plan.md`、运行已有全部测试。失败必须修复或停止报告。

## 阶段报告模板

```markdown
# Stage N Report
- Commit SHA:
- Environment:
- Commands executed:
- Tests passed / failed:
- Assets imported / generated:
- Default asset health:
- Artifacts produced:
- Performance metrics:
- Known limitations:
- Blocking issues:
- Rollback status:
- Decision: PASS / FAIL / WAITING FOR USER
```

## 阻塞规则（遇到即停止并报告，禁止假成功）

缺少 LLM/TTS API 密钥或 Provider 文档；GPU 不是 RTX 5090 或内存低于最低要求；官方模型权重无法下载或许可证不允许目标用途；默认人物/声音缺少合法授权或必需文件；默认资产未 READY；CUDA 扩展/SageAttention/官方 FP8 基准无法运行；音画同步自动测试不通过；缺少域名或 Cloudflare 凭据。

## 常用命令

```bash
make doctor       # 阶段0 环境检查
make seed         # 幂等导入默认资产
make test         # 单元 + 集成测试
make test-media   # 音画同步测试
make dev          # 本地开发（api + web）
make fmt          # ruff format + lint --fix
```
