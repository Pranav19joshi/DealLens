"""The Claude provider, without starting the real program."""

import asyncio
import json
import subprocess

import pytest

from deallens.llm import claude
from deallens.llm.base import LLMError, ask
from deallens.schemas import PeerIdeas

ANSWER = {"peers": [{"ticker": "TCS.NS", "name": "Tata Consultancy Services", "why_similar": "IT services"}]}
USAGE = {"input_tokens": 2, "cache_creation_input_tokens": 3, "cache_read_input_tokens": 1000, "output_tokens": 85}


@pytest.fixture
def run(monkeypatch):
    calls = []

    def _run(reply, code=0):
        def fake(command, **options):
            calls.append((command, options))
            return subprocess.CompletedProcess(command, code, reply if isinstance(reply, str) else json.dumps(reply), "")

        monkeypatch.setattr(claude, "find_claude", lambda: "claude.exe")
        monkeypatch.setattr(claude.subprocess, "run", fake)
        provider = claude.ClaudeProvider()
        return asyncio.run(ask(provider, "PROMPT", "company text", PeerIdeas)), provider, calls

    return _run


def test_answer_and_tokens(run):
    answer, provider, _ = run({"structured_output": ANSWER, "usage": USAGE})
    assert answer.peers[0].ticker == "TCS.NS" and provider.tokens == 1090


def test_claude_gets_no_tools_and_no_api_key(run, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    _, _, [(command, options)] = run({"structured_output": ANSWER})
    assert command[command.index("--tools") + 1] == "" and "--strict-mcp-config" in command
    assert options["input"] == "company text" and "company text" not in command
    assert not any(k.startswith(("ANTHROPIC", "CLAUDE")) for k in options["env"])


@pytest.mark.parametrize(
    "reply, message",
    [
        ({"is_error": True, "result": "You've hit your limit · resets 1pm"}, "limit is used up"),
        ({"is_error": True, "result": "Not logged in · Please run /login"}, "isn't signed in"),
        ("something broke", "something broke"),
    ],
)
def test_errors_are_plain_and_not_repeated(run, reply, message):
    with pytest.raises(LLMError, match=message):
        run(reply, code=1)


def test_missing_program(monkeypatch):
    monkeypatch.setattr(claude, "find_claude", lambda: None)
    with pytest.raises(LLMError, match="isn't installed"):
        claude.ClaudeProvider()
