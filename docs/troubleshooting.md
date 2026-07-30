# 故障排查 — CUDA / 模型 / FFmpeg / 网络

## CUDA 与 LiveAct

| 症状 | 排查 |
| --- | --- |
| `CUDA out of memory` | 确认 `--block_offload --t5_cpu --fp8_kv_cache` 已开启；`nvidia-smi` 检查残留进程；确认无第二个 GPU 任务（Redis 锁 `liveact:gpu_lock` 应为单持有者） |
| SageAttention 安装失败 | 需要 CUDA toolkit 与 torch 2.8 匹配版本；按锁定 Commit 的 SageAttention README 源码安装；失败即阶段5阻塞，如实报告 |
| 首次生成极慢 | 正常：模型加载 + 预热发生在 Worker 启动期；每轮对话禁止重新加载模型 |
| `--fps 24` 但吞吐只有 ~6 FPS | 正常：`--fps` 是视频时间轴，不是生成速度；1 秒 24 帧内容约需 4 秒生成 |

## 内存与卸载

| 症状 | 排查 |
| --- | --- |
| Block Offload 后系统内存暴涨 | 消费级路径需要大内存（官方建议 128GB+）；`free -h` 观察；内存不足是阶段5阻塞项，不得用 swap 掩盖 |
| 30 分钟内内存持续增长 | 视为不稳定，记录曲线并在阶段报告标注 FAIL |

## FFmpeg / ffprobe

| 症状 | 排查 |
| --- | --- |
| 合成后音画差 >100ms | 检查是否使用同一 WAV；`-af aresample=async=1:first_pts=0` 是否生效；`-shortest` 与 `+faststart` 参数 |
| 浏览器不能秒开 | 确认 `+faststart`（moov 前置）；确认前端 preload=auto 且等待 canplay |
| ffprobe 解析失败 | 文件损坏，禁止播放，删除并记录任务失败 |

## 网络与公网

| 症状 | 排查 |
| --- | --- |
| 手机麦克风无权限 | 必须 HTTPS 上下文（getUserMedia 要求）；检查 Tunnel/Caddy 证书 |
| WSS 频繁断开 | Cloudflare 代理 WebSocket 长连接在实际网络下需测试超时与重连；前端指数退避重连 |
| 媒体加载慢 | 检查上行带宽；确认 faststart；必要时切换局域网演示模式 |

## 资产与回退

| 症状 | 排查 |
| --- | --- |
| 健康检查 degraded | `/api/v1/health/default-assets` 查看缺失文件/哈希不匹配项，修复默认资产前不得对外声明可演示 |
| 声音突然变化无提示 | 禁止静默换声：检查 `asset.fallback` 事件是否送达前端；回退必须显式提示 |
| 删除资产后远端残留 | 检查 `DELETE_PENDING` 重试队列；Provider 删除失败不允许只删本地 |
