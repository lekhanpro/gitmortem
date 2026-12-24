"""Runs the real provider SDKs against a local HTTP server. No request leaves the machine."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from typer.testing import CliRunner

from gitmortem.cli import app
from gitmortem.config import ConfigError, build_llm_settings
from gitmortem.llm import LLMOrchestrationError, _parse_json_payload

ANSWER = {
    "root_cause": "The guard was removed.",
    "trigger": "Deploy",
    "timeline": [{"time": "T+0", "event": "Shipped", "hash": "abc"}],
    "immediate_actions": [{"action": "Revert", "owner": "on-call", "priority": "P0"}],
    "severity": "SEV2",
}


class FakeProvider:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.status = 200
        self.stop_reason: str | None = None
        self.text = f"```json\n{json.dumps(ANSWER)}\n```"
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                provider.requests.append((self.path, body))
                payload = json.dumps(provider.response(self.path)).encode()
                self.send_response(provider.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def response(self, path: str) -> dict:
        if self.status != 200:
            return {"error": {"type": "authentication_error", "message": "invalid key"}}
        if path.endswith("/messages"):
            return {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "test",
                "content": [{"type": "text", "text": self.text}],
                "stop_reason": self.stop_reason or "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        return {
            "id": "chat_1",
            "object": "chat.completion",
            "created": 0,
            "model": "test",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": self.stop_reason or "stop",
                    "message": {"role": "assistant", "content": self.text},
                }
            ],
        }


@pytest.fixture
def provider():
    fake = FakeProvider()
    thread = threading.Thread(target=fake.server.serve_forever, daemon=True)
    thread.start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def _run(repo, provider: FakeProvider, name: str):
    commit = repo.commit("break it", {"app.py": "print('unsafe')\n"})
    args = [commit, "--repo", str(repo.path), "--provider", name, "--base-url", provider.url]
    return CliRunner().invoke(app, [*args, "--api-key", "sk-test-secret"])


@pytest.mark.parametrize("name", ["groq", "openai", "anthropic", "openrouter", "compatible"])
def test_report_from_each_provider(repo, provider, name: str) -> None:
    result = _run(repo, provider, name)

    assert result.exit_code == 0, result.output
    assert "The guard was removed." in result.stdout
    assert "SEV2" in result.stdout
    assert len(provider.requests) == 3
    for _, body in provider.requests:
        # Parameters that these APIs reject.
        if name == "anthropic":
            assert "temperature" not in body
        if name == "openai":
            assert "temperature" not in body
            assert "max_tokens" not in body


def test_single_contributing_factor_is_not_split_into_letters(repo, provider) -> None:
    provider.text = json.dumps({**ANSWER, "contributing_factors": "no tests"})

    result = _run(repo, provider, "groq")

    assert result.exit_code == 0, result.output
    checklist_prompt = provider.requests[2][1]["messages"][1]["content"]
    assert "CONTRIBUTING FACTORS: no tests" in checklist_prompt


@pytest.mark.parametrize("name", ["groq", "anthropic"])
def test_api_error_is_a_message_without_a_traceback_or_the_key(repo, provider, name: str) -> None:
    provider.status = 401

    result = _run(repo, provider, name)

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert f"Request to provider '{name}'" in result.stderr
    assert "invalid key" in result.stderr
    assert "sk-test-secret" not in result.output


@pytest.mark.parametrize(
    ("name", "stop_reason", "message"),
    [
        ("groq", "length", "output limit"),
        ("anthropic", "max_tokens", "output limit"),
        ("anthropic", "refusal", "declined"),
    ],
)
def test_incomplete_answers_are_explained(
    repo, provider, name: str, stop_reason: str, message: str
) -> None:
    provider.stop_reason = stop_reason

    result = _run(repo, provider, name)

    assert result.exit_code == 1
    assert message in result.stderr


def test_settings_repr_hides_the_api_key() -> None:
    assert "sk-test-secret" not in repr(build_llm_settings(api_key="sk-test-secret"))


def test_provider_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITMORTEM_PROVIDER", "Anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")

    assert build_llm_settings().api_key == "from-env"
    assert build_llm_settings(provider="ollama").base_url == "http://localhost:11434/v1"
    with pytest.raises(ConfigError, match="Unsupported provider"):
        build_llm_settings(provider="nope")
    with pytest.raises(ConfigError, match="requires --base-url"):
        build_llm_settings(provider="compatible")


@pytest.mark.parametrize("text", ["no json", "[1, 2]", "{broken}"])
def test_unusable_model_output(text: str) -> None:
    with pytest.raises(LLMOrchestrationError):
        _parse_json_payload(text)
