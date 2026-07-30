# 资产制作与发布 — 系统默认 / 预置人物与声音

> 对应《数字人女友项目V1.0》§5.2、§5.3、§6.2、§6.3。**未获授权的素材不得导入。**

## 1. 默认人物发布包结构

```text
seeds/assets/appearances/default_01/
├── source.jpg                        # 授权原图
├── normalized/portrait_416x720.png
├── normalized/portrait_512x512.png
├── thumbnail.webp
├── states/idle/*.mp4                 # 待机循环（无声）
├── states/listening/*.mp4            # 聆听
├── states/acknowledging/*.mp4        # 即时反馈（点头/眨眼/微笑/歪头）
├── states/error_fallback/*.mp4       # 错误回退
├── preview/speaking_preview.mp4      # 固定测试句音画预览（通过 ffprobe 校验）
├── manifest.yaml                     # 版本/哈希/来源/授权引用
└── license-or-consent.pdf            # 或内部授权记录引用
```

## 2. manifest.yaml 字段

```yaml
asset_id: appearance_default_01
kind: appearance
source_type: SYSTEM_DEFAULT
version: 1
license_ref: "licenses/default_01-consent.pdf"   # 必填
source_desc: "授权来源说明"
preview_text: "你好，我是你的数字伙伴。"
files: { "<相对路径>": "<sha256>" }               # Seed 时校验
```

## 3. 发布门禁（人物）

标准化图片 → 状态素材（idle/listening/acknowledging/error_fallback）→ 固定测试句 LiveAct 预览 → ffprobe 校验（音画差 ≤100ms）→ 管理员人工验收 → `READY + PUBLISHED`。

## 4. 发布门禁（声音）

Provider Voice ID 可用 → 固定试听已缓存 → 中文测试集发音通过 → 核心情绪（温柔/开心/关心/平静）可接受 → 备用回退配置 → 授权与商用范围记录 → `READY + PUBLISHED`。

## 5. 管理员操作

- 导入：`POST /api/v1/admin/appearances/import` / `voices/import`（或 `python -m services.api.seed.run --extra seeds/preset_*.yaml`）
- 发布/下架：`POST /admin/{appearances|voices}/{id}/publish|unpublish`
- 更换默认：`PUT /admin/system-defaults`（单事务原子切换）
- 验收报告：`GET /admin/assets/validation-report`

## 6. 数量建议

MVP：1 默认人物 + 3-6 预置人物；1 默认声音 + 1 备用声音 + 9-24 预置声音。**不允许用未验收资产凑数。**
