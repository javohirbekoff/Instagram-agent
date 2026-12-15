"""The dashboard must send the field names the API expects."""

from pathlib import Path

from app.api.v1.agent import CommandIn

JS = (Path(__file__).resolve().parents[2] / "app" / "web" / "app.js").read_text("utf-8")


def test_agent_command_body_matches_api() -> None:
    assert list(CommandIn.model_fields) == ["text"]
    assert '"/api/v1/agent/command", { method: "POST", body: { text } }' in JS
