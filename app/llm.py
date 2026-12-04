"""LLM setup: Groq only.

Put your free Groq key in .env (get one at https://console.groq.com/keys):
    GROQ_API_KEY=gsk_...
Optional:
    GROQ_MODEL=llama-3.3-70b-versatile   (default)
    COOLTECH_LLM=offline                (force rule mode, e.g. no internet on demo day)

With no key, every agent runs in offline rule mode. The maths never depends on the LLM.
"""
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional, Type, TypeVar

from pydantic import BaseModel

DEFAULT_MODEL = "llama-3.3-70b-versatile"
T = TypeVar("T", bound=BaseModel)
_FAILED: set = set()
FORCE_OFFLINE = False   # set True to force the rule-based fallbacks (no Groq calls)


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    except ImportError:
        pass


def model_name() -> str:
    """'groq:<model>' when a key is set, otherwise 'offline'."""
    _load_dotenv()
    if FORCE_OFFLINE or os.getenv("COOLTECH_LLM", "").lower() == "offline" or not os.getenv("GROQ_API_KEY"):
        return "offline"
    return "groq:" + os.getenv("GROQ_MODEL", DEFAULT_MODEL)


@lru_cache(maxsize=None)
def _build(model: str):
    from langchain_groq import ChatGroq
    return ChatGroq(model=model, temperature=0.2, max_retries=2, timeout=30)


def get_llm():
    """The Groq chat model, or None in offline mode."""
    name = model_name()
    if name == "offline" or name in _FAILED:
        return None
    try:
        return _build(name.split(":", 1)[1])
    except Exception as exc:
        _FAILED.add(name)
        print(f"[llm] could not start Groq ({exc}); running in offline rule mode")
        return None


def structured_call(schema: Type[T], system: str, user: str, llm=None) -> Optional[T]:
    """Ask the LLM to fill a Pydantic schema. Returns None if offline or if the call fails,
    so every agent can fall back to its rule-based path instead of crashing mid-demo."""
    llm = llm if llm is not None else get_llm()
    if llm is None:
        return None
    try:
        return llm.with_structured_output(schema).invoke(
            [{"role": "system", "content": system}, {"role": "user", "content": user}])
    except Exception as exc:  # network, rate limit, bad JSON
        print(f"[llm] {schema.__name__} call failed, using rule-based fallback: {exc}")
        return None


def load_prompt(name: str) -> str:
    return (Path(__file__).parent / "prompts" / f"{name}.md").read_text(encoding="utf-8")
