.PHONY: doctor seed dev test test-unit test-integration test-media test-e2e fmt lint web-dev web-build

PYTHON ?= python
PYTEST ?= pytest

doctor:        ## 阶段0：环境检查（GPU/内存/磁盘/ffmpeg/redis）
	$(PYTHON) scripts/doctor.py

seed:          ## 初始化数据库并幂等导入系统默认资产
	$(PYTHON) -m services.api.seed.run

dev:           ## 本地开发：api(8000)
	$(PYTHON) -m uvicorn services.api.main:app --reload --host 0.0.0.0 --port 8000

web-dev:       ## 前端开发服务器
	cd apps/web && npm run dev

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
