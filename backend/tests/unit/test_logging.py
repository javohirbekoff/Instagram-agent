import json
import logging

from app.core.logging import JsonFormatter, SecretMaskingFilter, mask_mapping, mask_secrets


def test_masks_common_secret_shapes() -> None:
    text = (
        "GET /x?access_token=EAAB123&code=4/abc client_secret=shh "
        'Authorization: Bearer ya29.a0AfH6 {"api_key": "sk-ant-api03-abcdefghij"}'
    )
    masked = mask_secrets(text)
    for secret in ("EAAB123", "4/abc", "shh", "ya29.a0AfH6", "sk-ant-api03-abcdefghij"):
        assert secret not in masked
    assert "GET /x" in masked


def test_mask_mapping_recursive() -> None:
    data = {"user": "a", "access_token": "t", "nested": [{"client_secret": "s", "ok": 1}]}
    assert mask_mapping(data) == {
        "user": "a",
        "access_token": "***",
        "nested": [{"client_secret": "***", "ok": 1}],
    }


def test_filter_and_json_formatter() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "token=%s", ("abc123",), None)
    SecretMaskingFilter().filter(record)
    out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "token=***"
    assert out["level"] == "INFO"
