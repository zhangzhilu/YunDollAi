"""全局配置：只从环境变量 / .env 读取（pydantic-settings）。

禁止在代码中硬编码密钥；禁止把配置传给前端 Bundle。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 应用基础
    app_env: str = "development"
    app_base_url: str = "http://localhost:8000"
    secret_key: str = "dev_only_secret_change_me"
    jwt_secret: str = "dev_only_jwt_change_me"
    jwt_access_ttl_seconds: int = 1800
    jwt_refresh_ttl_seconds: int = 1209600
    database_url: str = "sqlite:///./data/app.db"
    redis_url: str = "redis://127.0.0.1:6379/0"

    # 系统默认资产与回退
    system_default_appearance_id: str = "appearance_default_01"
    system_default_voice_id: str = "voice_default_01"
    system_fallback_voice_id: str = "voice_fallback_01"
    seed_system_assets: bool = True
    require_default_assets_ready: bool = True
    allow_default_voice_fallback: bool = True
    allow_custom_voice_fallback: bool = True
    apply_profile_changes: str = "next_session"

    # LLM（OpenAI 兼容）
    llm_provider: str = "openai_compatible"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_temperature: float = 1.0  # kimi-k3 只允许 temperature=1
    llm_reasoning_effort: str = "low"  # 语音对话低延迟：kimi-k3 默认 max 会吃光 max_tokens 导致空回复

    # STT（FunASR Paraformer 默认；Qwen3-ASR 是 deprecated 回退）
    stt_provider: str = "paraformer-local"
    stt_language: str = "zh-CN"
    stt_base_url: str = ""
    stt_api_key: str = ""
    # FunASR 专用（仅 stt_provider=="paraformer-local" 生效）
    funasr_model: str = "paraformer-zh"
    funasr_model_revision: str = "v2.0.4"
    funasr_server_url: str = "http://127.0.0.1:10095"

    # TTS
    tts_provider: str = "mock"
    tts_base_url: str = ""
    tts_api_key: str = ""
    tts_model: str = ""

    # FlashHead Lite（2026-08-01 主路径）
    flashhead_repo_path: str = "third_party/SoulX-FlashHead"
    flashhead_model_path: str = ""
    flashhead_wav2vec_path: str = ""
    flashhead_model_type: str = "lite"
    flashhead_size: str = "512*512"  # 官方 Lite 输出 512×512（不是 416×720；上层 mux 时裁/加黑边）
    flashhead_fps: int = 25
    flashhead_block_offload: bool = True
    flashhead_t5_cpu: bool = True
    flashhead_job_timeout_seconds: int = 180
    flashhead_mock: bool = False  # 无 GPU 环境下测试用假 Worker；生产必须 false
    # 常驻服务（阶段 5.1，127.0.0.1:10099；模型常驻 + 启动预热，禁止冷启动）
    flashhead_server_url: str = "http://127.0.0.1:10099"
    flashhead_warmup_timeout_seconds: int = 900
    flashhead_warmup_poll_seconds: float = 3.0

    # LiveAct（2026-08-01 归档；保留 30 天回退窗口）
    liveact_repo_path: str = "third_party/SoulX-LiveAct"
    liveact_model_path: str = ""
    liveact_wav2vec_path: str = ""
    liveact_precision: str = "fp8"
    liveact_size: str = "416*720"
    liveact_fps: int = 24
    liveact_block_offload: bool = True
    liveact_t5_cpu: bool = True
    liveact_job_timeout_seconds: int = 180
    liveact_mock: bool = True  # 无 GPU 环境下测试用假 Worker；生产必须 false
    liveact_server_url: str = "http://127.0.0.1:10098"
    liveact_warmup_timeout_seconds: int = 900
    liveact_warmup_poll_seconds: float = 3.0

    # 资源限制
    max_active_gpu_jobs: int = 1
    max_upload_image_mb: int = 20
    max_upload_audio_mb: int = 100
    max_custom_appearances_per_user: int = 10
    max_custom_voices_per_user: int = 10
    media_root: str = "data/media"
    appearance_root: str = "data/appearances"
    voice_root: str = "data/voices"
    system_asset_root: str = "data/system_assets"

    # 实验 Feature Flag（默认全关）
    flashhead_fp4_experimental: bool = False
    flashhead_low_fps_experimental: bool = False
    liveact_fp4_experimental: bool = False
    liveact_low_fps_experimental: bool = False
    rife_interpolation_experimental: bool = False
    voice_design_experimental: bool = False

    # 公网
    cloudflare_tunnel_token: str = ""

    log_level: str = "INFO"

    # ---- 派生路径 ----
    @property
    def media_root_path(self) -> Path:
        return Path(self.media_root)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def validate_provider_keys(self) -> list[str]:
        """返回缺失的 Provider 配置说明（用于健康检查与启动日志，不泄露密钥本身）。

        本地微服务（loopback base_url，如 Qwen3-ASR/Qwen3-TTS）不做鉴权，免密钥。
        """
        missing: list[str] = []
        if not self.llm_api_key:
            missing.append("LLM_API_KEY")
        if self.tts_provider != "mock" and not self.tts_api_key and not is_loopback_url(self.tts_base_url):
            missing.append("TTS_API_KEY")
        if (
            self.stt_provider not in {"mock", "paraformer-local"}
            and not self.stt_api_key
            and not is_loopback_url(self.stt_base_url)
        ):
            missing.append("STT_API_KEY")
        return missing


def is_loopback_url(url: str) -> bool:
    """本地微服务（如 Qwen3-ASR/Qwen3-TTS）不做鉴权，免密钥。"""
    return url.startswith(("http://127.0.0.1", "http://localhost", "https://127.0.0.1", "https://localhost"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
