"""Picks the provider named by LLM_PROVIDER in .env."""

import os

from deallens.llm.base import LLMError, LLMProvider
from deallens.llm.claude import ClaudeProvider
from deallens.llm.gemini import GeminiProvider
from deallens.llm.groq import GroqProvider

PROVIDERS = {"claude": ClaudeProvider, "gemini": GeminiProvider, "groq": GroqProvider}


def make_provider() -> LLMProvider:
    name = os.environ.get("LLM_PROVIDER", "").strip().lower() or "gemini"
    if name not in PROVIDERS:
        raise LLMError(f"LLM_PROVIDER is '{name}'. Use one of: {', '.join(PROVIDERS)}.")
    return PROVIDERS[name]()
