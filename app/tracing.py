"""LangSmith tracing for the LangGraph negotiation.

LangGraph traces every node and Groq call automatically once tracing is on.
Put these in .env:
    LANGSMITH_TRACING=true
    LANGSMITH_API_KEY=lsv2_...
    LANGSMITH_ENDPOINT=https://api.smith.langchain.com
    LANGSMITH_AGENT_ID=cool-tech
    LANGSMITH_AGENT_ENVIRONMENT=local

Traces go to the agent "cool-tech", environment "local", in LangSmith.
An agent address and LANGSMITH_PROJECT must not be set together (LangSmith then
traces nothing), so configure() removes a leftover project name.
"""
import logging
import os

log = logging.getLogger(__name__)

DEFAULTS = {
    "LANGSMITH_ENDPOINT": "https://api.smith.langchain.com",
    "LANGSMITH_AGENT_ID": "cool-tech",
    "LANGSMITH_AGENT_ENVIRONMENT": "local",
}
LEGACY_DESTINATIONS = ("LANGSMITH_PROJECT", "LANGCHAIN_PROJECT", "LANGCHAIN_SESSION")


def tracing_on() -> bool:
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(os.getenv("LANGSMITH_API_KEY"))


def configure() -> None:
    """Called once at import (app/__init__.py) after .env is loaded."""
    if not tracing_on():
        return
    for name, value in DEFAULTS.items():
        if not os.getenv(name):
            os.environ[name] = value
    for name in LEGACY_DESTINATIONS:
        if os.environ.pop(name, None):
            log.info("Removed %s: traces go to agent %s instead.", name, os.environ["LANGSMITH_AGENT_ID"])


def destination() -> str:
    """Short text for the page header."""
    if not tracing_on():
        return "LangSmith tracing: off"
    return (f"LangSmith tracing: on (agent {os.getenv('LANGSMITH_AGENT_ID')}, "
            f"{os.getenv('LANGSMITH_AGENT_ENVIRONMENT')})")


def run_config(thread_id: str, persona: str, customer_id: str, mode: str) -> dict:
    """LangGraph config with a readable run name, tags and metadata for LangSmith.

    thread_id is the negotiation id, so all rounds of one negotiation group into
    one LangSmith thread.
    """
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 200,
        "run_name": f"negotiation:{persona}:{customer_id}",
        "tags": ["cooltech", mode, persona],
        "metadata": {"thread_id": thread_id, "customer_id": customer_id, "persona": persona,
                     "buyer_mode": mode, "app": "cooltech-deal-desk"},
    }


def flush() -> None:
    """Send any traces still queued. Command-line scripts call this before exiting."""
    if not tracing_on():
        return
    try:
        from langchain_core.tracers.langchain import wait_for_all_tracers
        wait_for_all_tracers()
    except Exception:  # noqa: BLE001 - tracing must never break the app
        pass


def project_url() -> str:
    return "https://smith.langchain.com/"
