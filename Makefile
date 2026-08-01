.PHONY: doctor seed dev test test-unit test-integration test-media test-e2e fmt lint web-dev web-build speech-up speech-down flashhead-up flashhead-down liveact-up liveact-down

PYTHON ?= python
PYTEST ?= pytest
# FunASR/Paraformer CPU STT（2026-08-01 新）—— 仍可降级用 `ASR_BACKEND=qwen` 切回旧 Qwen3-ASR HTTP
ASR_PYTHON ?= /usr/local/miniconda3/envs/yundoll-funasr/bin/python
ASR_BACKEND ?= funasr
TTS_PYTHON ?= /usr/local/miniconda3/envs/yundoll-tts/bin/python
# FlashHead Lite（2026-08-01 新主路径，GPU0 单卡）
FLASHHEAD_PYTHON ?= /usr/local/miniconda3/envs/flashhead/bin/python
FLASHHEAD_REPO ?= $(CURDIR)/third_party/SoulX-FlashHead
FLASHHEAD_CKPT ?= $(CURDIR)/data/models/SoulX-FlashHead-1_3B/Model_Lite
FLASHHEAD_W2V ?= $(CURDIR)/data/models/wav2vec2-base-960h
FLASHHEAD_FPS ?= 24
FLASHHEAD_PORT ?= 10099
# LiveAct 旧路径：仅供对照基准；2026-08-01 起不进生产演示
LIVEACT_PYTHON ?= /usr/local/miniconda3/envs/liveact/bin/python
LIVEACT_REPO ?= $(CURDIR)/third_party/SoulX-LiveAct
LIVEACT_CKPT ?= $(CURDIR)/data/models/LiveAct
LIVEACT_W2V ?= $(CURDIR)/data/models/chinese-wav2vec2-base
LIVEACT_FPS ?= 12
LIVEACT_RIFE_MODEL ?= $(CURDIR)/data/models/RIFE/v4.26/flownet.pkl
LIVEACT_PORT ?= 10098

doctor:        ## 阶段0：环境检查（GPU/内存/磁盘/ffmpeg/redis）
	$(PYTHON) scripts/doctor.py

seed:          ## 初始化数据库并幂等导入系统默认资产
	$(PYTHON) -m services.api.seed.run

dev:           ## 本地开发：api(8000)
	$(PYTHON) -m uvicorn services.api.main:app --reload --host 0.0.0.0 --port 8000

web-dev:       ## 前端开发服务器
	cd apps/web && npm run dev

speech-up:     ## 启动本地语音微服务：FunASR/Paraformer(10095→CPU) + Qwen3-TTS(10097→GPU1)
	@mkdir -p data/logs
	setsid nohup $(ASR_PYTHON) -m services.speech.funasr_server --port 10095 > data/logs/asr.log 2>&1 &
	QWEN_TTS_CUDA_DEVICE=cuda:1 setsid nohup $(TTS_PYTHON) services/voice/qwen_tts_server.py > data/logs/tts.log 2>&1 &

speech-down:   ## 停止本地语音微服务
	-pkill -f "[f]unasr_server"
	-pkill -f "[q]wen_tts_server.py"

flashhead-up:  ## 启动 SoulX-FlashHead Lite 常驻出片服务（GPU0 单卡；127.0.0.1:10099；启动即预热）
	@mkdir -p data/logs
	CUDA_VISIBLE_DEVICES=0 setsid nohup $(FLASHHEAD_PYTHON) $(CURDIR)/services/flashhead_worker/server.py \
	  --ckpt_dir $(FLASHHEAD_CKPT) --wav2vec_dir $(FLASHHEAD_W2V) \
	  --size $${FLASHHEAD_SIZE:-416*720} --fps $(FLASHHEAD_FPS) --port $(FLASHHEAD_PORT) \
	  --t5_cpu --block_offload \
	  > $(CURDIR)/data/logs/flashhead-server.log 2>&1 &
	@echo "flashhead-server 启动中（GPU0 单卡装载+预热 2-3 分钟）：tail -f data/logs/flashhead-server.log"

flashhead-down: ## 停止 FlashHead Lite Worker
	-pkill -f "[f]lashhead_worker/server.py"
	@sleep 3
	-pkill -9 -f "[f]lashhead_worker/server.py"

liveact-up:    ## 启动 LiveAct 常驻出片服务（双卡SP，127.0.0.1:10098，启动即预热）
	@mkdir -p data/logs
	# 禁 FP4 GEMM：2026-08-01 实锤其为噪点根因（noise_pred 衰减 ~4×，去噪失败；
	# 同权重同输入 bf16+fp8_kv 单卡官方路径出片干净，见 LOCKS.md「FP4 噪点」）
	cd $(LIVEACT_REPO) && \
	USE_CHANNELS_LAST_3D=1 LIVEACT_SP_ATTN=SAGE_AUTO CUDA_VISIBLE_DEVICES=0,1 \
	LIVEACT_REPO_DIR=$(LIVEACT_REPO) \
	setsid nohup $(LIVEACT_PYTHON) -m torch.distributed.run --nproc_per_node=2 --master_port 29500 \
	  $(CURDIR)/services/liveact_worker/server.py \
	  --size 416*720 --ckpt_dir $(LIVEACT_CKPT) --wav2vec_dir $(LIVEACT_W2V) \
	  --fps $(LIVEACT_FPS) --t5_cpu --block_offload --port $(LIVEACT_PORT) \
	  $(if $(LIVEACT_RIFE_MODEL),--rife_model $(LIVEACT_RIFE_MODEL) --rife_target_fps 24,) \
	  > $(CURDIR)/data/logs/liveact-server.log 2>&1 &
	@echo "liveact-server 启动中（模型装载+torch.compile 预热需数分钟）：tail -f data/logs/liveact-server.log"

liveact-down:  ## 停止 LiveAct 常驻出片服务
	-pkill -f "[l]iveact_worker/server.py"
	@sleep 3
	-pkill -9 -f "[l]iveact_worker/server.py"

web-build:     ## 前端构建
	cd apps/web && npm run build

test: test-unit test-integration  ## 单元 + 集成测试

test-unit:
	$(PYTEST) tests/unit -q

test-integration:
	$(PYTEST) tests/integration -q

test-media:    ## 音画同步测试（需要 ffmpeg/ffprobe）
	$(PYTEST) tests/media_sync -q

test-e2e:      ## E2E（需要 Playwright 与运行中的服务）
	$(PYTEST) tests/e2e -q

fmt:           ## 格式化 + 自动修复
	ruff format .
	ruff check --fix .

lint:          ## 静态检查
	ruff check .
	ruff format --check .

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'
