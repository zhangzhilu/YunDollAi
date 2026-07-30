# 实施计划 — 当前阶段、完成项、阻塞项、下一步

> 每阶段完成后更新本文件并输出 `docs/stages/stage-N-report.md`。最后更新：2026-07-30。

## 阶段总览

| 阶段 | 主题 | 状态 | 报告 |
| --- | --- | --- | --- |
| 0 | 硬件、版本与授权锁定 | ✅ 完成（含 1 项许可证阻塞上报） | [stage-0-report](stages/stage-0-report.md) |
| 1 | 语音基础链路 | ✅ 完成（真实 Provider 验收待密钥） | [stage-1-report](stages/stage-1-report.md) |
| 2 | 默认角色与资产目录 | ✅ 完成（合成占位资产，待授权素材替换） | [stage-2-report](stages/stage-2-report.md) |
| 3 | 网页与选择业务 | ✅ 完成（真机麦克风待 HTTPS 实测） | [stage-3-report](stages/stage-3-report.md) |
| 4 | 自定义照片与声音 | ⬜ 未开始 | — |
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
| B3 | 缺少 LLM / TTS / STT Provider API 密钥 | 1、4 | 在 `.env` 填入 `LLM_*`、`TTS_*`、`STT_*` |
| B4 | 缺少默认人物/默认声音的授权素材 | 2 | 提供授权照片与声音试听，放入 `seeds/` |
| B5 | 缺少域名与 Cloudflare Tunnel 凭据 | 8 | 提供域名与 `CLOUDFLARE_TUNNEL_TOKEN` |

## 下一步

按阶段顺序执行阶段 4（自定义照片与声音）。阻塞项不阻塞代码开发的部分继续推进；涉及阻塞项的验收如实标注 WAITING FOR USER。

演示路径（mock 链路）：`make seed && make dev` + `cd apps/web && npm run dev`，浏览器打开 http://127.0.0.1:5173 注册即达对话页；填入 LLM/TTS/STT 密钥（B3）后可走真实语音对话。
