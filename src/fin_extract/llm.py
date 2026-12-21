"""The LLM, hidden behind one tiny interface so we can swap it (fake, cached, real) without touching the pipeline."""
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fin_extract.config import CACHE_DIR


@dataclass
class LLMResult:
    text: str                 # the raw reply (we expect JSON)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class LLMClient(Protocol):
    name: str
    def complete(self, system: str, user: str) -> LLMResult: ...


class FakeLLM:
    """A mock: a stand-in object that returns a canned reply and calls nothing. Used in tests."""
    name = "fake"

    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    def complete(self, system: str, user: str) -> LLMResult:
        self.calls += 1
        return LLMResult(text=self.reply)


class CacheMiss(Exception):
    pass


class CachedLLM:
    """Reads replies from data/cache/llm/. If the reply isn't saved yet, it FAILS instead of calling anything paid."""

    def __init__(self, model_name: str, inner: LLMClient | None = None):
        self.name = model_name
        self.inner = inner          # None = cache only (no network, no cost)

    def _path(self, system: str, user: str) -> Path:
        key = hashlib.sha256(f"{self.name}\n{system}\n{user}".encode()).hexdigest()
        return CACHE_DIR / "llm" / f"{key}.json"

    def save(self, system: str, user: str, result: LLMResult) -> None:
        path = self._path(system, user)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result.__dict__, indent=2))

    def complete(self, system: str, user: str) -> LLMResult:
        path = self._path(system, user)
        if path.exists():
            return LLMResult(**json.loads(path.read_text()))
        if self.inner is None:
            raise CacheMiss(f"No saved reply for this prompt ({path.name}). Nothing was called.")
        result = self.inner.complete(system, user)
        self.save(system, user, result)
        return result
