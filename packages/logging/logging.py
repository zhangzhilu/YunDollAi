"""结构化日志（structlog）。

约束：日志不得记录完整密码、API Key、JWT、原始声纹特征（《数字人女友项目V1.0》§13.5）。
"""

from __future__ import annotations

import logging
import re

import structlog

_SENSITIVE_PATTERNS = re.compile(
    r"(password|api[_-]?key|authorization|bearer|jwt|token|secret)['\"]?\s*[:=]\s*['\"]?[^\s,'\"]+",
    re.IGNORECASE,
)


def _redact(_logger: logging.Logger, _method: str, event_dict: dict) -> dict:
    """对 event 与字符串字段做密钥脱敏。"""
    for key, value in list(event_dict.items()):
        if isinstance(value, str):
            event_dict[key] = _SENSITIVE_PATTERNS.sub(r"\1=<redacted>", value)
    return event_dict


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _redact,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.dev.ConsoleRenderer()
            if level.upper() == "DEBUG"
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level.upper(), logging.INFO)),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
