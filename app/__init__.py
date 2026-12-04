"""CoolTech deal desk. Loads .env once so GROQ_API_KEY and LangSmith settings apply everywhere."""
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

from app import tracing as _tracing  # noqa: E402

_tracing.configure()   # LangSmith: agent cool-tech, environment local (see app/tracing.py)
