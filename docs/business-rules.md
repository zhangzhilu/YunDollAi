# 业务规则 — 默认 / 预置 / 自定义资产

> 对应《数字人女友项目V1.0》§1.2、§5、§6、§2.8。本文是资产激活、删除、回退与会话快照的唯一权威规则。

## 1. 三层资产模型

| 层级 | 人物形象 source_type | 声音 source_type | 可见性 | 删除 |
| --- | --- | --- | --- | --- |
| 系统默认 | SYSTEM_DEFAULT | SYSTEM_DEFAULT | 所有用户 | 用户不可删；更换默认必须先指定新默认（单事务） |
| 系统预置 | SYSTEM_PRESET | SYSTEM_PRESET | 所有用户（READY+PUBLISHED） | 管理员可下架；不破坏已有会话快照 |
| 用户私有 | USER_CUSTOM | USER_CLONE / USER_DESIGN | 仅所有者与管理员 | 可删：先原子切换引用到默认 → 软删除 → 异步清理 |

人物形象与声音是**独立资产**，由 `character_profile` 组合（`appearance_asset_id` + `voice_asset_id` + `persona_config`）。只有 `READY` 且可见的资产可被选择。

## 2. 默认资产规则

- 系统必须始终存在且仅存在一个 `READY` 的默认人物与默认声音。
- 设置新默认：**单事务**内校验新资产 `READY` → 清除旧默认标记 → 设置新默认。禁止"没有默认"或"两个默认"。
- 默认资产文件缺失/损坏时，`/api/v1/health` 必须返回 `degraded/not_ready`。
- 首次登录：无 CharacterProfile 的用户自动绑定默认人物 + 默认声音，直接进入对话页。

## 3. 选择与激活（原子事务）

`PUT /api/v1/me/character-profile/selection`：

1. 同事务内校验人物与声音均 `READY` 且可见；任一项不满足 → **整体回滚**，返回结构化错误。
2. 无活跃会话 → 直接更新 CharacterProfile。
3. 有活跃会话 → 写入 `pending_profile`，下一会话应用（`apply_mode=NEXT_SESSION`）。
4. 试听 / 预览不改变当前配置。

## 4. 会话快照

- 创建会话时复制 `appearance_asset_id/version`、`voice_asset_id/version`、provider、provider_voice_id、persona_version、liveact_model_version 到 `session_asset_snapshots`。
- 当前会话只读快照；管理员下架、用户改配置不影响已开始会话。
- 自定义资产删除前：引用原子切换到默认 → 资产置 `DELETE_PENDING` → 异步清理（含 Provider 远端）→ `DELETED`；清理失败进重试队列，禁止只删本地记录。

## 5. 回退规则

| 场景 | 行为 |
| --- | --- |
| 选中人物资产损坏 | 当前会话保持安全待机；下一会话回退系统默认人物并告警 |
| 选中声音不可用 | 按 `ALLOW_DEFAULT_VOICE_FALLBACK` / `ALLOW_CUSTOM_VOICE_FALLBACK` 使用默认/备用声音；**必须显式提示，禁止静默换声** |
| TTS Provider 故障 | 允许回退时切备用默认声音并提示；否则播放无声安抚反馈，不提交 LiveAct |
| 默认资产未 READY | 健康检查失败，系统不得声明可演示 |

## 6. 自定义资产门禁

- 照片：JPG/JPEG/PNG/WebP ≤20MB；真实 MIME 校验；去 EXIF/GPS；单人脸、清晰度、亮度、遮挡、姿态、面积检测；结构化错误码（NO_FACE / MULTIPLE_FACES / FACE_TOO_SMALL / POSE_TOO_LARGE / IMAGE_TOO_DARK / IMAGE_TOO_BLURRY / FACE_OCCLUDED / UNSUPPORTED_FORMAT / FILE_TOO_LARGE / RIGHTS_NOT_CONFIRMED / PREVIEW_GENERATION_FAILED）。
- 声音：授权声明 + 随机挑战句 + 质量检测（静音/削波/噪声/有效语音比例）+ STT 校验 + Provider 创建 + 多组试听 + 用户确认 → READY。
- 处理异步进行；失败不影响当前角色；可重试或删除。
- 数量上限：`MAX_CUSTOM_APPEARANCES_PER_USER` / `MAX_CUSTOM_VOICES_PER_USER`。

## 7. 审计

默认变更、发布/下架、克隆、删除、登录、配置变更全部写 `audit_logs`（操作者、对象、前后状态、时间、IP 摘要）。日志不得记录密码、API Key、JWT、原始声纹特征。
