import os
import sys
from pathlib import Path

# Offline, fast embeddings for tests (no model download needed).
os.environ.setdefault("COOLTECH_EMBEDDINGS", "hash")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["COOLTECH_LLM"] = "offline"   # deterministic rule mode; LLM paths use a fake model
import tempfile  # noqa: E402
os.environ["COOLTECH_OUTPUT_DIR"] = tempfile.mkdtemp(prefix="cooltech_test_out_")   # quotations + outbox
for _k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "DEMO_EMAIL"):   # tests never send real email
    os.environ.pop(_k, None)


class FakeLLM:
    """Stands in for a chat model: returns a preset object per schema name, or raises."""

    def __init__(self, outputs):
        self.outputs = outputs

    def with_structured_output(self, schema):
        out = self.outputs.get(schema.__name__)

        class _Runner:
            def invoke(self, _messages):
                if out is None or isinstance(out, Exception):
                    raise out or RuntimeError("no output configured")
                return out
        return _Runner()
