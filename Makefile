.PHONY: doctor seed dev test test-unit test-integration test-media test-e2e fmt lint web-dev web-build speech-up speech-down liveact-up liveact-down

PYTHON ?= python
PYTEST ?= pytest
ASR_PYTHON ?= /usr/local/miniconda3/envs/yundoll-asr/bin/python
TTS_PYTHON ?= /usr/local/miniconda3/envs/yundoll-tts/bin/python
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

speech-up:     ## 启动本地语音微服务：Qwen3-ASR(10096→GPU0) + Qwen3-TTS(10097→GPU1)
	@mkdir -p data/logs
	setsid nohup $(ASR_PYTHON) services/speech/qwen_asr_server.py > data/logs/asr.log 2>&1 &
	QWEN_TTS_CUDA_DEVICE=cuda:1 setsid nohup $(TTS_PYTHON) services/voice/qwen_tts_server.py > data/logs/tts.log 2>&1 &

speech-down:   ## 停止本地语音微服务
	-pkill -f "[q]wen_asr_server.py"
	-pkill -f "[q]wen_tts_server.py"

liveact-up:    ## 启动 LiveAct 常驻出片服务（双卡SP，127.0.0.1:10098，启动即预热）
	@mkdir -p data/logs
	cd $(LIVEACT_REPO) && \
	USE_CHANNELS_LAST_3D=1 LIVEACT_SP_ATTN=SAGE_AUTO CUDA_VISIBLE_DEVICES=0,1 \
	LIVEACT_REPO_DIR=$(LIVEACT_REPO) \
	setsid nohup $(LIVEACT_PYTHON) -m torch.distributed.run --nproc_per_node=2 --master_port 29500 \
	  $(CURDIR)/services/liveact_worker/server.py \
	  --size 416*720 --ckpt_dir $(LIVEACT_CKPT) --wav2vec_dir $(LIVEACT_W2V) \
	  --fps $(LIVEACT_FPS) --fp4_gemm --t5_cpu --block_offload --port $(LIVEACT_PORT) \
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
