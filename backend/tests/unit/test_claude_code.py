"""Claude-subscription provider (`claude -p`) against a fake CLI. No real Claude calls."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from app.integrations.llm.base import LLMError, LLMRetryableError
from app.integrations.llm.claude_code import ClaudeCodeProvider, auth_status, parse_result

posix_only = pytest.mark.skipif(os.name == "nt", reason="fake CLI is a POSIX script")

FAKE = r'''#!{python}
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True, "authMethod": "claude.ai"}})); sys.exit(0)
prompt = sys.stdin.read()
system = open(args[args.index("--system-prompt-file") + 1], encoding="utf-8").read()
record = {{"args": args, "prompt": prompt, "system": system,
          "has_api_key": "ANTHROPIC_API_KEY" in os.environ,
          "oauth": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"), "cwd": os.getcwd()}}
open(os.environ["FAKE_CLAUDE_LOG"], "w", encoding="utf-8").write(json.dumps(record))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                  "result": "{{\"ok\": true}}", "session_id": "s1",
                  "usage": {{"input_tokens": 11, "output_tokens": 7}}}}))
'''


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    exe = tmp_path / "claude"
    exe.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api-should-not-leak")
    return str(exe), log


@posix_only
async def test_runs_cli_with_subscription_safe_flags(fake_claude) -> None:  # type: ignore[no-untyped-def]
    exe, log = fake_claude
    r = await ClaudeCodeProvider(exe, "sonnet", 30, oauth_token="tok-123").complete_json(
        system="SYS", user="Python haqida post", max_tokens=1000)
    assert r.text == '{"ok": true}' and r.provider == "claude_code" and r.model == "sonnet"
    assert (r.input_tokens, r.output_tokens) == (11, 7)
    rec = json.loads(log.read_text(encoding="utf-8"))
    args = rec["args"]
    assert args[0] == "-p" and "--output-format" in args and "json" in args
    assert "--tools=" in args  # all tools disabled (Windows-safe spelling)
    assert args[args.index("--max-turns") + 1] == "1"
    assert "--no-session-persistence" in args and "--strict-mcp-config" in args
    assert "--bare" not in args  # bare mode ignores the subscription login
    assert rec["prompt"] == "Python haqida post"  # prompt goes through stdin, not argv
    assert rec["system"].startswith("SYS") and "JSON" in rec["system"]
    assert rec["has_api_key"] is False  # never bill an API key instead of the subscription
    assert rec["oauth"] == "tok-123"
    assert "xasan-claude-" in rec["cwd"]  # empty temp dir: no project files / CLAUDE.md


@posix_only
def test_auth_status_reports_subscription(fake_claude) -> None:  # type: ignore[no-untyped-def]
    exe, _ = fake_claude
    st = auth_status(exe, None)
    assert st["installed"] and st["logged_in"] and st["subscription"]
    assert st["auth_method"] == "claude.ai"


def test_missing_cli_is_clear_error() -> None:
    p = ClaudeCodeProvider("/nonexistent/claude", "", 5)
    with pytest.raises(LLMError, match="topilmadi"):
        p._run("s", "u")


@pytest.mark.parametrize(("payload", "exc", "text"), [
    ({"is_error": True, "result": "API Error: 529 overloaded"}, LLMRetryableError, "band"),
    ({"is_error": True, "result": "Claude usage limit reached"}, LLMError, "limit"),
    ({"is_error": True, "result": "Invalid API key · Please run /login"}, LLMError, "kirish"),
])
def test_error_results(payload, exc, text) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(exc, match=text):
        parse_result(json.dumps(payload), 1, "")


def test_non_json_output_mentions_login() -> None:
    with pytest.raises(LLMError, match="kirilmagan"):
        parse_result("", 1, "Not logged in. Please run claude auth login")


def test_registry_prefers_enabled_subscription(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pydantic_settings")
    from app.core.config import Settings
    from app.integrations.llm import claude_code
    from app.integrations.llm.registry import get_llm, provider_statuses

    monkeypatch.setattr(claude_code, "find_claude", lambda path: "/usr/bin/claude")
    off = Settings(gemini_api_key="g", gemini_model="m")
    assert get_llm(off).name == "gemini"
    on = Settings(gemini_api_key="g", gemini_model="m", claude_code_enabled="on")
    assert next(s for s in provider_statuses(on) if s.name == "claude_code").connected
    assert get_llm(on).name == "claude_code"


@posix_only
async def test_slow_cli_times_out_without_retry_storm(tmp_path: Path) -> None:
    exe = tmp_path / "claude"
    exe.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(5)\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(LLMError) as info:
        await ClaudeCodeProvider(str(exe), "", 0.5).complete_json(system="s", user="u",
                                                                   max_tokens=10)
    # Not retryable: generate_structured must not wait the full timeout three more times.
    assert not isinstance(info.value, LLMRetryableError)
    assert "javob bermadi" in info.value.message


def test_registry_uses_claude_code_timeout() -> None:
    from app.core.config import Settings
    from app.integrations.llm import registry

    s = Settings(claude_code_enabled="on", claude_code_path=sys.executable,
                 claude_code_timeout_seconds=450)
    provider = registry.get_llm(s)
    assert provider.name == "claude_code" and provider._timeout == 450  # type: ignore[attr-defined]


def test_child_env_strips_every_anthropic_override(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations.llm.claude_code import child_env
    for k, v in {"ANTHROPIC_API_KEY": "sk-ant-api-x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:31415",
                 "ANTHROPIC_MODEL": "auto", "ANTHROPIC_AUTH_TOKEN": "t",
                 "CLAUDE_CODE_OAUTH_TOKEN": "inherited", "KEEP_ME": "1"}.items():
        monkeypatch.setenv(k, v)
    env = child_env(None)
    assert not any(k.upper().startswith("ANTHROPIC_") for k in env)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env and env["KEEP_ME"] == "1"
    assert child_env("sk-ant-oat01-abc")["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-abc"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in child_env("sk-ant-api03-abc")


def test_credit_balance_error_explains_subscription() -> None:
    out = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Credit balance is too low"})
    with pytest.raises(LLMError, match="obuna"):
        parse_result(out, 1, "")


async def test_api_key_in_token_field_is_rejected() -> None:
    p = ClaudeCodeProvider("claude", "", 30, oauth_token="sk-ant-api03-xyz")
    with pytest.raises(LLMError, match="API kalit"):
        await p.complete_json(system="s", user="u", max_tokens=10)


def test_pasted_token_is_cleaned() -> None:
    from app.integrations.llm.claude_code import child_env, clean_token

    raw = '  "sk-ant-oat01-abc\n  def-ghi"  '
    assert clean_token(raw) == "sk-ant-oat01-abcdef-ghi"
    assert clean_token("CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-x") == "sk-ant-oat01-x"
    assert child_env(raw)["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-abcdef-ghi"


def test_rejected_token_explains_where_to_fix_it() -> None:
    import json

    from app.integrations.llm.base import LLMError
    from app.integrations.llm.claude_code import parse_result

    out = json.dumps({"is_error": True, "subtype": "success",
                      "result": "Failed to authenticate. API Error: 401 Invalid bearer token"})
    with pytest.raises(LLMError, match="setup-token"):
        parse_result(out, 1, "")


def test_numbers_are_not_model_names() -> None:
    from app.integrations.llm.claude_code import usable_model

    assert usable_model("180") == "" and usable_model(" 300 ") == "" and usable_model(None) == ""
    assert usable_model("sonnet") == "sonnet"
    assert usable_model(" claude-sonnet-5-5 ") == "claude-sonnet-5-5"
    assert usable_model("opus[1m]") == "opus[1m]"


@posix_only
async def test_number_in_model_field_uses_plan_default(fake_claude) -> None:  # type: ignore[no-untyped-def]
    exe, log = fake_claude
    await ClaudeCodeProvider(exe, "180", 30).complete_json(system="S", user="u", max_tokens=10)
    assert "--model" not in json.loads(log.read_text(encoding="utf-8"))["args"]


BAD_MODEL = r'''#!{python}
import json, os, sys
args = sys.argv[1:]
sys.stdin.read()
open(os.environ["FAKE_CLAUDE_LOG"], "a", encoding="utf-8").write(json.dumps(args) + "\n")
if "--model" in args:
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": True,
                      "result": "There's an issue with the selected model (gpt-9). It may not "
                                "exist or you may not have access to it."}}))
    sys.exit(1)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                  "result": "{{}}", "modelUsage": {{"claude-sonnet-5-5": {{}}}}}}))
'''


@posix_only
async def test_unavailable_model_falls_back_to_plan_default(  # type: ignore[no-untyped-def]
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "claude"
    exe.write_text(BAD_MODEL.format(python=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.txt"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    r = await ClaudeCodeProvider(str(exe), "gpt-9", 30).complete_json(
        system="S", user="u", max_tokens=10)
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2 and "--model" in calls[0] and "--model" not in calls[1]
    assert r.model == "claude-sonnet-5-5"


def test_weekly_limit_gives_reset_time() -> None:
    from datetime import UTC, datetime

    from app.integrations.llm.base import LLMLimitError
    from app.integrations.llm.claude_code import limit_resets_at

    now = datetime(2026, 12, 15, 7, 40, tzinfo=UTC)
    msg = "You've hit your weekly limit · resets 10am (UTC)"
    assert limit_resets_at(msg, now) == datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    assert limit_resets_at("limit · resets 6am (UTC)", now) == datetime(2026, 12, 16, 6, 0, tzinfo=UTC)
    assert limit_resets_at("limit resets Dec 17, 3:30pm (UTC)", now) == \
        datetime(2026, 12, 17, 15, 30, tzinfo=UTC)
    assert limit_resets_at("Claude usage limit reached", now) is None
    with pytest.raises(LLMLimitError) as e:
        parse_result(json.dumps({"is_error": True, "result": msg}), 0, "")
    assert e.value.resets_at is not None and "haftalik" in e.value.message
