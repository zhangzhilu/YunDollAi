# 基准测试 — FP8/FP4、延迟、显存与媒体同步

> 对应《数字人女友项目V1.0》§8、§15。任何"看起来成功"必须有日志、媒体文件和测试报告佐证。

## 1. 官方 FP8 基准（阶段5 门禁）

锁定 Commit `ac8579b` 的单卡 RTX 5090 路径：

```bash
USE_CHANNELS_LAST_3D=1 CUDA_VISIBLE_DEVICES=0 \
python generate.py --size 416*720 --ckpt_dir $LIVEACT_MODEL_PATH \
  --wav2vec_dir $LIVEACT_WAV2VEC_PATH --fps 24 \
  --input_json examples/example.json \
  --fp8_kv_cache --block_offload --t5_cpu --dura_print
```

通过条件：无 OOM/CUDA 错误；30 分钟稳定；记录真实 FPS、显存、内存到阶段5报告。官方参考：约 6 FPS（吞吐，非时间轴）。

## 2. 延迟指标（每轮记录到 generation_jobs.metrics）

| 指标 | 记录点 |
| --- | --- |
| vad_end_ms | 最后一个语音块 → VAD 结束 |
| stt_final_ms | VAD 结束 → 最终文本 |
| llm_first_token_ms | 请求 → 首 Token |
| first_segment_ms | 请求 → 首个自然短句 |
| tts_ms | 短句 TTS 耗时与音频时长 |
| liveact_ms | 视频生成耗时、媒体时长、RTF |
| mux_ms | FFmpeg 合成耗时 |
| validate_ms | ffprobe 校验耗时 |
| client_canplay_ms | URL 发出 → 浏览器 canplay |
| interrupt_stop_ms | 用户发声 → 前端停止旧媒体（目标 ≤300ms） |

## 3. RTF 与播放策略

RTF = 生成耗时 ÷ 媒体时长。≤0.9 可尝试持续流式；0.9-1.2 安全缓冲；1.2-2.0 分段生成后播放；>2.0 完整短句生成后播放（**MVP 默认**）。

## 4. 媒体同步校验（tests/media_sync）

- 音视频首 PTS = 0；时长差 ≤100ms；帧率与配置一致；帧数 ≥ 时长×目标帧率（容差内）；文件非空且不超过异常上限。
- 校验失败的媒体**不得**进入 ready 状态。

## 5. FP4 进入正式配置的条件（阶段9）

速度相对 FP8 可重复显著提升；嘴唇无持续闪烁/融化；牙齿/口腔无结构异常；眼睛无异常跳动；身份长时间无漂移；30 分钟无崩溃；同一套音画校验全部通过。
