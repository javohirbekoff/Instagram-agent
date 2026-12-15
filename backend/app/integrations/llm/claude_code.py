"""Claude via the official Claude Code CLI, signed in with the user's Claude subscription.

Anthropic's help center (Oct 2026): when signed in with a Claude plan, ``claude -p`` draws
from the subscription's usage limits. So this provider runs ``claude -p`` as a subprocess:

* no tools (``--tools ""``), one turn, no MCP servers, no saved session, our own system prompt;
* runs in an empty temporary directory so no project files / CLAUDE.md are read;
* every ``ANTHROPIC_*`` variable (API key, auth token, base URL, model) is removed from the
  child environment — otherwise Claude Code would bill an API key or talk to a proxy instead
  of using the subscription;
* on a server, ``CLAUDE_CODE_OAUTH_TOKEN`` (from ``claude setup-token``) authenticates it.

``subprocess.run`` in a worker thread (not asyncio subprocesses) because the Windows dev
server runs on a SelectorEventLoop, which cannot spawn asyncio subprocesses.
CLI reference: https://code.claude.com/docs/en/cli-reference
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.integrations.llm.base import LLMError, LLMLimitError, LLMResult, LLMRetryableError

log = logging.getLogger(__name__)

# Anything that would route Claude Code away from the subscription login: API keys/tokens,
# a custom ANTHROPIC_BASE_URL (local proxies), forced models, cloud providers.
_STRIP_ENV = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
              "CLAUDE_CODE_OAUTH_TOKEN")
_STRIP_PREFIXES = ("ANTHROPIC_",)
_SUBSCRIPTION_HELP = ("Claude Code obuna (Pro/Max) o'rniga API kalit/Console akkaunt orqali "
                      "ishlayapti. Tekshiring: 1) saytdagi 'Claude Code token' maydoni bo'sh "
                      "bo'lsin (u yerga sk-ant-api... kalit qo'yilmaydi); 2) terminalda "
                      "`claude auth status` — authMethod 'claude.ai' bo'lishi kerak, aks holda "
                      "`claude` → /logout → /login → Claude account with subscription; "
                      "3) ~/.claude/settings.json ichida ANTHROPIC_* yoki apiKeyHelper bo'lmasin; "
                      "4) serverni yangi terminalda qayta ishga tushiring.")
TOKEN_HELP = ("Kompyuteringizda `claude setup-token` ni qayta ishga tushirib, chiqqan tokenni "
              "bitta qatorda, qo'shtirnoqsiz qo'ying. Saytdagi «API kalitlar → Claude Code "
              "token» maydoni to'ldirilgan bo'lsa, u Railway'dagi CLAUDE_CODE_OAUTH_TOKEN dan "
              "ustun turadi: yangi tokenni o'sha maydonga qo'ying yoki maydonni tozalang.")
JSON_ONLY = ("\n\nOUTPUT RULES: reply with exactly ONE JSON object and nothing else — no markdown "
             "fences, no commentary. You have no tools; do not try to use any.")


def find_claude(path_setting: str) -> str | None:
    """Resolve the CLI (claude.exe / claude.cmd on Windows via PATHEXT)."""
    candidate = (path_setting or "claude").strip()
    if os.path.sep in candidate or (os.altsep and os.altsep in candidate):
        return candidate if Path(candidate).is_file() else None
    return shutil.which(candidate)


def is_api_key(token: str | None) -> bool:
    """An Anthropic Console API key (billed per token), not a subscription OAuth token."""
    return bool(token) and str(token).strip().startswith("sk-ant-api")


def clean_token(token: str | None) -> str:
    """Pasting from a terminal often adds line breaks inside the token, quotes around it or
    the variable name in front of it; none of those are part of the token."""
    t = "".join((token or "").split())
    if t.upper().startswith("CLAUDE_CODE_OAUTH_TOKEN="):
        t = t.split("=", 1)[1]
    return t.strip("\"'`")


def child_env(oauth_token: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in _STRIP_ENV and not k.upper().startswith(_STRIP_PREFIXES)}
    token = clean_token(oauth_token)
    if token and not is_api_key(token):
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


_TASHKENT = ZoneInfo("Asia/Tashkent")
_RESETS = re.compile(
    r"resets\s+(?:at\s+)?(?:(?P<mon>[A-Za-z]{3})[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)?\s*(?:\((?P<tz>[^)]+)\))?", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def limit_resets_at(message: str, now: datetime | None = None) -> datetime | None:
    """'You've hit your weekly limit · resets 10am (UTC)' -> the next such moment (aware)."""
    m = _RESETS.search(message or "")
    if not m:
        return None
    now = now or datetime.now(UTC)
    try:
        tz = ZoneInfo((m["tz"] or "UTC").strip())
    except (KeyError, ValueError):
        tz = UTC  # type: ignore[assignment]
    hour = int(m["h"]) % 12 + (12 if (m["ap"] or "").lower() == "pm" else 0) \
        if m["ap"] else int(m["h"])
    if hour > 23:
        return None
    local_now = now.astimezone(tz)
    day = local_now.date()
    if m["mon"] and m["mon"][:3].lower() in _MONTHS:
        month = _MONTHS.index(m["mon"][:3].lower()) + 1
        try:
            day = day.replace(month=month, day=int(m["day"]))
        except ValueError:
            return None
        if day < local_now.date() - timedelta(days=1):
            day = day.replace(year=day.year + 1)
    at = datetime(day.year, day.month, day.day, hour, int(m["m"] or 0), tzinfo=tz)
    if not m["mon"]:
        while at <= local_now:
            at += timedelta(days=1)
    return at.astimezone(UTC)


def _short(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text[:limit]


def parse_result(stdout: str, returncode: int, stderr: str) -> dict[str, Any]:
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        hint = _short(stderr) or _short(stdout) or f"exit code {returncode}"
        low = hint.lower()
        if "login" in low or "auth" in low or "credential" in low:
            raise LLMError("Claude Code'ga kirilmagan. Kompyuterda `claude` ni ochib, Pro "
                           f"akkauntingiz bilan kiring. ({hint})") from None
        raise LLMError(f"Claude Code kutilmagan javob qaytardi: {hint}") from None
    if not isinstance(data, dict):
        raise LLMError("Claude Code kutilmagan javob formatini qaytardi")
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        msg = _short(str(data.get("result") or data.get("subtype") or "error"))
        low = msg.lower()
        if "overloaded" in low or "rate" in low or "timeout" in low or "529" in low:
            raise LLMRetryableError(f"Claude vaqtincha band: {msg}")
        if "credit balance" in low or "billing" in low:
            raise LLMError(f"{_SUBSCRIPTION_HELP} ({msg})")
        if "limit" in low:
            resets = limit_resets_at(msg)
            when = (f" {resets.astimezone(_TASHKENT):%d.%m %H:%M} da (Toshkent vaqti) qayta "
                    "ishlaydi." if resets else "")
            kind = "haftalik" if "week" in low else "vaqtinchalik"
            raise LLMLimitError(f"Claude obunangizning {kind} limiti tugadi.{when} Agent shu "
                                f"vaqtgacha kutadi. ({msg})", resets_at=resets)
        if "401" in low or "invalid bearer" in low:
            raise LLMError(f"Claude Code tokeni qabul qilinmadi ({msg}). {TOKEN_HELP}")
        if "login" in low or "auth" in low or "api key" in low:
            raise LLMError(f"Claude Code'ga kirish kerak: {msg}")
        raise LLMError(f"Claude Code xatosi: {msg}")
    return data


_MODEL_RE = re.compile(r"[A-Za-z][\w.\-:/\[\]]{1,99}")


def usable_model(value: str | None) -> str:
    """A model name/alias the CLI can take ("sonnet", "claude-sonnet-5-5"), else "".

    Numbers such as "180" (often a timeout typed into the wrong field) are not models;
    "" lets the CLI use the subscription's default model.
    """
    v = (value or "").strip().strip("\"'`")
    return v if _MODEL_RE.fullmatch(v) else ""


def _is_bad_model_error(exc: LLMError) -> bool:
    low = str(exc).lower()
    return "selected model" in low or "model not found" in low or "invalid model" in low


class ClaudeCodeProvider:
    name = "claude_code"

    def __init__(self, exe: str, model: str, timeout: float, oauth_token: str | None = None) -> None:
        self._exe, self._timeout, self._token = exe, timeout, oauth_token
        self.model = usable_model(model)

    def _command(self, system_file: Path) -> list[str]:
        # "--tools=" (no tools) instead of "--tools" "": an empty argv item is mangled when
        # Windows runs the npm "claude.cmd" shim through cmd.exe.
        cmd = [self._exe, "-p", "--output-format", "json", "--max-turns", "1", "--tools=",
               "--no-session-persistence", "--strict-mcp-config",
               "--system-prompt-file", str(system_file)]
        if self.model:
            cmd += ["--model", self.model]
        return cmd

    def _run(self, system: str, user: str) -> LLMResult:
        try:
            return self._run_once(system, user)
        except LLMError as exc:
            if not self.model or not _is_bad_model_error(exc):
                raise
            # The chosen model isn't on this plan: fall back to the plan's default model.
            log.warning("Claude Code: model %r is not available, using the plan default", self.model)
            self.model = ""
            return self._run_once(system, user)

    def _run_once(self, system: str, user: str) -> LLMResult:
        if is_api_key(self._token):
            raise LLMError("'Claude Code token' maydoniga API kalit (sk-ant-api...) qo'yilgan. "
                           "U obuna emas, pul yechadi. Maydonni bo'shating — kompyuterda "
                           "`claude` login yetarli; serverda `claude setup-token` tokeni kerak.")
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="xasan-claude-") as tmp:
            system_file = Path(tmp) / "system.txt"
            system_file.write_text(system + JSON_ONLY, encoding="utf-8")
            try:
                proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
                    self._command(system_file), input=user, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=self._timeout, cwd=tmp,
                    env=child_env(self._token), check=False,
                )
            except FileNotFoundError as exc:
                raise LLMError("Claude Code topilmadi. Uni o'rnating yoki CLAUDE_CODE_PATH ni "
                               "to'g'rilang.") from exc
            except subprocess.TimeoutExpired as exc:
                # Not retried: a second identical wait would most likely time out again.
                raise LLMError(f"Claude Code {int(self._timeout)} soniyada javob bermadi. "
                               "Qayta urinib ko'ring yoki CLAUDE_CODE_TIMEOUT_SECONDS ni "
                               "oshiring.") from exc
        data = parse_result(proc.stdout, proc.returncode, proc.stderr)
        usage = data.get("usage") or {}
        model = self.model or next(iter((data.get("modelUsage") or {}).keys()), "") or "claude-plan"
        return LLMResult(
            text=str(data.get("result") or ""), provider=self.name, model=model,
            input_tokens=int(usage.get("input_tokens") or 0)
            + int(usage.get("cache_read_input_tokens") or 0)
            + int(usage.get("cache_creation_input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            request_id=str(data.get("session_id") or "") or None,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        # max_tokens: Claude Code manages output length itself; the prompt asks for one object.
        return await asyncio.to_thread(self._run, system, user)


def auth_status(exe: str, oauth_token: str | None, timeout: float = 20) -> dict[str, Any]:
    """`claude auth status` (exit 0 = signed in). Returns a small, secret-free summary."""
    try:
        proc = subprocess.run(  # noqa: S603
            [exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, env=child_env(oauth_token), check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {"installed": not isinstance(exc, FileNotFoundError), "logged_in": False,
                "detail": "Claude Code topilmadi" if isinstance(exc, FileNotFoundError)
                else "Javob bermadi"}
    info: dict[str, Any] = {}
    try:
        info = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        info = {}
    method = str(info.get("authMethod") or "")
    return {"installed": True, "logged_in": proc.returncode == 0,
            "auth_method": method or None,
            # claude.ai / oauth_token = Claude subscription; api_key* = billed per token.
            "subscription": method in ("claude.ai", "oauth_token")
            or (bool(oauth_token) and not is_api_key(oauth_token)),
            "detail": None if proc.returncode == 0 else _short(proc.stderr or proc.stdout or "")}
