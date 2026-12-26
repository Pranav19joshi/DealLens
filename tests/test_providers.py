"""Choosing a provider, and Groq's requests and errors. No network."""

import asyncio
import json

import pytest
import requests

from deallens.llm.base import LLMError, ask
from deallens.llm.gemini import GeminiProvider
from deallens.llm.groq import GroqProvider, strict_schema
from deallens.llm.providers import make_provider
from deallens.schemas import PeerIdeas

ANSWER = json.dumps({"peers": [{"ticker": "A", "name": "A Limited", "why_similar": "Same business"}]})


def reply(status=200, body=None, headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(body or {"choices": [{"message": {"content": ANSWER}}]}).encode()
    r.headers.update(headers or {})
    return r


@pytest.fixture
def groq(monkeypatch):
    """Returns a function that runs one job against the given replies."""
    sent, waits = [], []

    async def no_wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr("deallens.llm.base.asyncio.sleep", no_wait)

    def run(*replies):
        left = list(replies)

        def post(url, **kwargs):
            sent.append(kwargs)
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr("deallens.llm.groq.requests.post", post)
        return asyncio.run(ask(GroqProvider(api_key="test"), "PROMPT", "text", PeerIdeas))

    run.sent, run.waits = sent, waits
    return run


@pytest.mark.parametrize("value, expected", [("groq", GroqProvider), (" Gemini ", GeminiProvider), ("", GeminiProvider)])
def test_env_line_picks_the_provider(monkeypatch, value, expected):
    monkeypatch.setenv("LLM_PROVIDER", value)
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    assert isinstance(make_provider(), expected)


def test_unknown_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "other")
    with pytest.raises(LLMError, match="gemini, groq"):
        make_provider()


def test_groq_needs_a_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    with pytest.raises(LLMError, match="GROQ_API_KEY is empty"):
        GroqProvider()


def test_groq_request(groq):
    assert groq(reply()).peers[0].ticker == "A"
    body = groq.sent[0]["json"]
    assert "tools" not in body
    assert body["response_format"]["json_schema"]["strict"] is True


def test_strict_schema_covers_nested_and_optional_fields():
    schema = strict_schema(
        {
            "properties": {"a": {"type": "string"}, "b": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "required": ["a"],
            "$defs": {"Inner": {"type": "object", "properties": {"c": {"type": "string"}}}},
        }
    )
    assert schema["required"] == ["a", "b"] and schema["additionalProperties"] is False
    assert schema["$defs"]["Inner"]["required"] == ["c"]
    assert schema["$defs"]["Inner"]["additionalProperties"] is False


def test_answer_rejected_by_groq_is_retried_with_the_reason(groq):
    rejected = reply(400, {"error": {"message": "category must be one of", "code": "json_validate_failed"}})
    assert groq(rejected, reply()).peers[0].ticker == "A"
    assert "category must be one of" in groq.sent[1]["json"]["messages"][0]["content"]
    with pytest.raises(LLMError, match="invalid answer twice"):
        groq(rejected, rejected)


def test_groq_waits_as_long_as_it_is_told(groq):
    groq(reply(429, headers={"retry-after": "42"}), requests.ConnectionError("down"), reply())
    assert groq.waits == [42, 15]


@pytest.mark.parametrize("status, headers", [(429, {"retry-after": "9000"}), (401, {}), (413, {})])
def test_groq_stops_when_waiting_wont_help(groq, status, headers):
    with pytest.raises(LLMError, match=str(status)):
        groq(reply(status, {"error": {"message": "no"}}, headers))
    assert groq.waits == []
