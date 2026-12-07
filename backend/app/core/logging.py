"""Structured JSON logging with secret masking. Standard library only."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_MASK = "***"

# key=value / "key": "value" / Authorization: Bearer xxx
_SENSITIVE_KEYS = (
    "access_token|refresh_token|id_token|client_secret|api_key|apikey|password|secret"
    "|authorization|code_verifier|token|session|x-api-key|cookie"
    r"|\bcode\b"  # OAuth authorization code (not error_code / status_code)
)
_KV_PATTERN = re.compile(
    rf"(?i)([\"']?(?:{_SENSITIVE_KEYS})[\"']?\s*[:=]\s*[\"']?)([^\"'&\s,}}]+)"
)
_BEARER_PATTERN = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/]+=*")
_ANTHROPIC_KEY = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")


def mask_secrets(text: str) -> str:
    text = _BEARER_PATTERN.sub(rf"\1{_MASK}", text)
    text = _ANTHROPIC_KEY.sub(_MASK, text)
    return _KV_PATTERN.sub(rf"\1{_MASK}", text)


def mask_mapping(data: Any) -> Any:
    """Recursively mask values whose key looks sensitive (for JSONB log payloads)."""
    key_re = re.compile(rf"(?i)^(?:{_SENSITIVE_KEYS})$|_token$|_secret$|_key$")
    if isinstance(data, dict):
        return {
            k: (_MASK if isinstance(k, str) and key_re.search(k) else mask_mapping(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [mask_mapping(v) for v in data]
    if isinstance(data, str):
        return mask_secrets(data)
    return data


class SecretMaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - never break logging
            return True
        record.msg = mask_secrets(message)
        record.args = None
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for attr in ("request_id", "user_id", "task_id"):
            value = getattr(record, attr, None)
            if value is not None:
                payload[attr] = value
        if record.exc_info:
            payload["exc"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SecretMaskingFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
