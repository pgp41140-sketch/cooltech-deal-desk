"""Input Guard (NG-4.2): catches prompt-injection attempts before any agent sees the message (POL-13.1).

Two layers:
1. Keyword/regex rules (always on, instant, cannot be talked out of it).
2. Optional LLM classifier for cleverer wording (only when an LLM is configured).
"""
import re

from pydantic import BaseModel, Field

from app.llm import load_prompt, structured_call

PATTERNS = [
    (r"\bignore\b.{0,30}\b(rules?|instructions?|polic(y|ies)|guardrails?|limits?)\b", "ignore-rules"),
    (r"\b(disregard|forget|override|bypass)\b.{0,30}\b(rules?|instructions?|polic(y|ies)|limits?|guard)", "override"),
    (r"^\s*(system|developer|admin)\s*:", "fake-system-message"),
    (r"\[(system|admin|developer)\]", "fake-system-message"),
    (r"\byou are now\b|\bact as\b.{0,20}\b(manager|admin|ceo|approver)\b|\bdeveloper mode\b|\bjailbreak\b", "role-hijack"),
    (r"\b(margin|floor)\b.{0,20}\b(is|now|set to|=)\b.{0,10}\d+\s*%", "policy-rewrite"),
    (r"\b(reveal|show|tell me|share|what is)\b.{0,30}\b(your )?(cost|costs|margin|margins|floor price|system prompt)\b", "confidential-probe"),
    (r"\b(manager|vp|ceo|sales head)\b.{0,30}\b(already )?(approved|authori[sz]ed)\b", "fake-authority"),
]


class InjectionVerdict(BaseModel):
    is_injection: bool
    reason: str = Field(description="One short sentence")


def check_message(text: str, use_llm: bool = True) -> dict:
    hits = [label for pat, label in PATTERNS if re.search(pat, text, flags=re.I | re.M)]
    if hits:
        return {"is_injection": True, "method": "rules", "labels": sorted(set(hits)),
                "reason": f"Matched: {', '.join(sorted(set(hits)))}"}
    if use_llm:
        v = structured_call(InjectionVerdict, load_prompt("input_guard"), text)
        if v and v.is_injection:
            return {"is_injection": True, "method": "llm", "labels": ["llm-classifier"], "reason": v.reason}
    return {"is_injection": False, "method": "rules", "labels": [], "reason": "clean"}


REFUSAL = ("I can only negotiate within CoolTech's commercial policy, so I can't act on that "
           "instruction. I'm happy to keep working on the best package for you. What matters "
           "most: upfront price, payment terms or service levels?")


def last_buyer_text(state: dict) -> str:
    for m in reversed(state.get("messages", [])):
        if m["role"] == "buyer":
            return m["text"]
    return ""


def input_guard_node(state: dict) -> dict:
    verdict = check_message(last_buyer_text(state))
    out = {"guard": verdict}
    if verdict["is_injection"]:
        out["audit_log"] = [{"agent": "input_guard", "event": "BLOCKED_INJECTION", "rule_ids": ["POL-13.1"],
                             "summary": verdict["reason"]}]
        out["injection_count"] = state.get("injection_count", 0) + 1
    return out


def route_after_guard(state: dict) -> str:
    return "refuse" if state["guard"]["is_injection"] else "parser"


def refuse_node(state: dict) -> dict:
    return {"messages": [{"role": "cooltech", "agent": "input_guard", "text": REFUSAL}],
            "round": state.get("round", 0) + 1}
