# API 契约 — REST 与 WebSocket

> 对应《数字人女友项目V1.0》§11。实现位于 `services/api`，契约测试位于 `tests/integration`。

Base URL：`{APP_BASE_URL}/api/v1`。除 `/auth/login` 与 `/health*` 外均需 `Authorization: Bearer <access_token>`。

## 1. 认证

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/auth/register` | 注册（用户名+密码，Argon2 哈希） |
| POST | `/auth/login` | 登录，返回 access/refresh token；无 profile 时自动绑定默认角色 |
| POST | `/auth/refresh` | 刷新 access token |
| POST | `/auth/logout` | 登出（吊销 refresh） |

## 2. 系统默认与目录

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/catalog/defaults` | 系统默认人物/声音/回退声音 |
| GET | `/catalog/appearances?scope=all\|system\|mine` | 人物目录（系统 READY+PUBLISHED ∪ 我的 READY） |
| GET | `/catalog/voices?scope=all\|system\|mine` | 声音目录 |
| GET | `/catalog/appearances/{id}` | 人物详情（含状态素材/预览 URL） |
| GET | `/catalog/voices/{id}` | 声音详情 |

## 3. 自定义人物

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/appearances/custom` | multipart 上传照片 + `rights_confirmed=true`；异步 Provisioning |
| GET | `/appearances/{id}/status` | 状态与进度/错误码 |
| POST | `/appearances/{id}/retry` | FAILED 资产重新处理 |
| POST | `/appearances/{id}/confirm-preview` | 用户确认预览 → READY |
| DELETE | `/appearances/{id}` | 引用先切默认 → 软删除 → 异步清理 |

## 4. 声音

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/voices/preview` | 试听（`voice_id` + `text`），返回音频 URL；不改当前配置 |
| POST | `/voices/design` | 文字设计声音（Feature Flag + Provider 能力门禁） |
| POST | `/voices/clone` | 克隆：授权声明 + 挑战句 + 参考音频/文本；异步 |
| GET | `/voices/clone/challenge` | 获取随机挑战句 |
| GET | `/voices/{id}/status` | 克隆状态与试听列表 |
| POST | `/voices/{id}/confirm-preview` | 用户确认试听 → READY |
| DELETE | `/voices/{id}` | 引用先切默认 → Provider 删除失败置 DELETE_PENDING 重试 |

## 5. 角色配置

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/me/character-profile` | 当前 profile + pending_profile |
| PUT | `/me/character-profile/selection` | 原子选择：`{appearance_asset_id, voice_asset_id, apply_mode}` |
| POST | `/me/character-profile/combination-preview` | 按需生成组合预览（缓存键见下） |
| POST | `/me/character-profile/apply-pending` | 手动应用 pending（无活跃会话时） |

组合预览缓存键：`appearance_version + voice_version + preview_text_hash + liveact_model_version`。禁止预生成笛卡尔积。

## 6. 会话与健康

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/sessions` | 创建会话（生成不可变资产快照） |
| GET | `/sessions/{id}` | 会话状态与快照 |
| POST | `/sessions/{id}/cancel` | 取消当前 generation |
| DELETE | `/sessions/{id}` | 结束会话 |
| GET | `/health` | 总健康（默认资产未 READY → `degraded`） |
| GET | `/health/default-assets` | 默认资产文件/哈希/解码自检 |
| GET | `/health/flashhead` | FlashHead Worker 预热状态（2026-08-01 取代 `/health/liveact`） |
| GET | `/health/speech` | 语音链路状态 |
| GET | `/metrics` | 运行指标 |

## 7. WebSocket

`wss://{host}/ws/v1/sessions/{session_id}?token=<access_token>`

上行：二进制 PCM 块（16kHz int16 mono，20-40ms/块）；JSON 控制 `{"type":"input.cancel"}`。

下行事件：

```jsonc
{"type":"state.changed","state":"listening","turn_id":"turn_008"}
{"type":"session.profile.snapshot","appearance_asset_id":"...","voice_asset_id":"..."}
{"type":"transcript.user.partial","text":"我今天有一点..."}
{"type":"transcript.user.final","text":"我今天有一点累。"}
{"type":"transcript.assistant","text":"听起来你今天真的很累。"}
{"type":"response.video.ready","generation_id":"generation_008","url":"/media/session_001/turn_008/response_01.mp4","duration_ms":1280,"emotion":"concerned"}
{"type":"asset.processing.progress","asset_type":"appearance","asset_id":"...","state":"provisioning","progress":65}
{"type":"response.cancelled","generation_id":"generation_008"}
{"type":"asset.fallback","asset_type":"voice","from":"...","to":"...","reason":"provider_unavailable"}
```

## 8. 错误格式

```json
{"error": {"code": "ASSET_NOT_READY", "message": "...", "detail": {}}}
```

自定义照片错误码：`NO_FACE | MULTIPLE_FACES | FACE_TOO_SMALL | POSE_TOO_LARGE | IMAGE_TOO_DARK | IMAGE_TOO_BLURRY | FACE_OCCLUDED | UNSUPPORTED_FORMAT | FILE_TOO_LARGE | RIGHTS_NOT_CONFIRMED | PREVIEW_GENERATION_FAILED`。
