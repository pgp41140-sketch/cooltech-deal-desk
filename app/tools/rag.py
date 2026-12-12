"""Dynamic RAG over the company policy using ChromaDB.

How it works:
1. policy.md plus every .md / .txt file in data/policy_updates/ is split into one chunk per rule,
   tagged with its section. A rule does not need a code: a bullet or paragraph without one gets an
   automatic ID (for example POL-14.A1 or UPD-2), so new policy can be written in plain English.
2. The index refreshes itself: when any policy file is added, edited or deleted, the next lookup
   re-reads the files, adds or updates the changed rules and drops the ones that were removed.
2. Each chunk is embedded and stored in a Chroma collection.
3. Agents either ask a question ("can we give Net 60?") and get the closest rules
   back (semantic search), or fetch an exact rule by its ID to quote it.

Embeddings:
- Default: Chroma's built-in all-MiniLM-L6-v2 model (runs locally, free, ~80 MB
  download on first use, no API key).
- Set COOLTECH_EMBEDDINGS=hash to use a tiny keyword-hashing embedder instead.
  It works fully offline and is what the tests use, so they stay fast.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

from app.tools.data_loader import DATA_DIR, policy_path

RULE_RE = re.compile(r"^[-*]?\s*\*\*([A-Z]{2,6}-\d+(?:\.\d+)*)\*\*:?\s+(.*)$")
SECTION_RE = re.compile(r"^#{2,3}\s+(?:(\d+)\.\s+)?(.+)$")
BULLET_RE = re.compile(r"^(?:[-*]|\d+[.)])\s+(.+)$")
COLLECTION = "cooltech_policy"


@dataclass
class PolicyChunk:
    rule_id: str
    section: str
    text: str

    def as_citation(self) -> str:
        return f"[{self.rule_id}] {self.text}"


def updates_dir() -> Path:
    return Path(os.getenv("COOLTECH_POLICY_UPDATES_DIR", DATA_DIR / "policy_updates"))


def update_prefix(path: Path | str) -> str:
    """Rule-ID prefix for an update file, e.g. 20261212_091500_delivery.md -> UPD-1212.0915.00."""
    stem = Path(path).stem
    if m := re.match(r"\d{4}(\d{4})_(\d{4})(\d{2})", stem):
        return f"UPD-{m.group(1)}.{m.group(2)}.{m.group(3)}"
    return "UPD-" + re.sub(r"[^A-Za-z0-9]+", "", stem)[:14].upper()


def policy_files() -> List[Path]:
    """policy.md first, then every update file (oldest name first, so later files read as newer)."""
    files = [Path(policy_path())]
    d = updates_dir()
    if d.is_dir():
        files += sorted(p for p in d.iterdir() if p.suffix.lower() in (".md", ".txt") and p.is_file())
    return files


def parse_policy(path: Path | str | None = None, auto_prefix: Optional[str] = None) -> List[PolicyChunk]:
    """Split a policy file into one chunk per rule.

    Rules with an ID (**POL-2.1** ...) keep it. Any other bullet or paragraph is still a rule:
    it gets an automatic ID, so nobody has to invent policy codes.
    """
    path = Path(path or policy_path())
    prefix = auto_prefix or ("POL" if path.name == "policy.md" else update_prefix(path))
    chunks: List[PolicyChunk] = []
    section, sec_no, auto_n, para = "General", "", 0, []

    def add_auto(text: str) -> None:
        nonlocal auto_n
        text = text.strip()
        if len(text) < 12:                        # skip stray words and separators
            return
        auto_n += 1
        rid = f"{prefix}-{sec_no}.A{auto_n}" if prefix == "POL" and sec_no else f"{prefix}-{auto_n}"
        chunks.append(PolicyChunk(rid, section, text))

    def flush() -> None:
        if para:
            add_auto(" ".join(para))
            para.clear()

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line == "---" or line.startswith("# ") or (line.startswith("_") and line.endswith("_")):
            flush()
            continue
        if m := SECTION_RE.match(line):
            flush()
            sec_no = m.group(1) or ""
            section = f"{sec_no}. {m.group(2)}" if sec_no else m.group(2).strip()
            auto_n = 0
        elif m := RULE_RE.match(line):
            flush()
            chunks.append(PolicyChunk(m.group(1), section, m.group(2).strip()))
        elif m := BULLET_RE.match(line):
            flush()
            add_auto(m.group(1).replace("**", ""))
        elif line.startswith("|"):
            flush()                                # tables in policy are reference only
        elif prefix != "POL" or section != "General":
            para.append(line.replace("**", ""))
    flush()
    if prefix == "POL":                            # policy.md intro text is not a rule
        chunks = [c for c in chunks if c.section != "General"]
    return chunks


def load_all_policy() -> List[PolicyChunk]:
    """Every rule from every policy file. A later file can restate a rule ID to replace it."""
    by_id: Dict[str, PolicyChunk] = {}
    for f in policy_files():
        for c in parse_policy(f):
            by_id[c.rule_id] = c
    return list(by_id.values())


def policy_fingerprint() -> tuple:
    return tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in policy_files() if p.exists())


class HashEmbedding(EmbeddingFunction[Documents]):
    """Offline keyword embedder: hashes words and word pairs into a fixed vector."""

    DIM = 512

    def __init__(self) -> None:
        pass

    @staticmethod
    def name() -> str:
        return "cooltech_hash"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(config: dict) -> "HashEmbedding":
        return HashEmbedding()

    def __call__(self, input: Documents) -> Embeddings:
        out = []
        for doc in input:
            words = re.findall(r"[a-z0-9]+", doc.lower())
            vec = [0.0] * self.DIM
            for tok in words + [a + "_" + b for a, b in zip(words, words[1:])]:
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                vec[h % self.DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


def _embedding_function(kind: Optional[str] = None):
    kind = (kind or os.getenv("COOLTECH_EMBEDDINGS", "default")).lower()
    if kind == "hash":
        return HashEmbedding()
    from chromadb.utils import embedding_functions
    return embedding_functions.DefaultEmbeddingFunction()


class PolicyRAG:
    def __init__(self, policy_file: Path | str | None = None,
                 persist_dir: Optional[str] = None, embeddings: Optional[str] = None):
        self._fixed_file = policy_file
        client = chromadb.PersistentClient(path=persist_dir) if persist_dir else chromadb.EphemeralClient()
        ef = _embedding_function(embeddings)
        name = f"{COLLECTION}_{ef.name()}".replace("-", "_")
        self.collection = client.get_or_create_collection(name, embedding_function=ef,
                                                          metadata={"hnsw:space": "cosine"})
        self._lock = threading.Lock()
        self._fp: tuple = ()
        self._checked = 0.0
        self.chunks: List[PolicyChunk] = []
        self.by_id: Dict[str, PolicyChunk] = {}
        self.loaded_at = ""
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> bool:
        """Re-index when a policy file was added, changed or removed. Returns True if it re-indexed."""
        if not force and time.monotonic() - self._checked < 1.0:
            return False
        self._checked = time.monotonic()
        fp = (("fixed", str(self._fixed_file)),) if self._fixed_file else policy_fingerprint()
        if not force and fp == self._fp:
            return False
        with self._lock:
            chunks = parse_policy(self._fixed_file) if self._fixed_file else load_all_policy()
            new_ids = {c.rule_id for c in chunks}
            stale = [i for i in self.by_id if i not in new_ids]
            if not self.by_id:                    # first load: clear anything left in a persisted index
                stale = [i for i in self.collection.get()["ids"] if i not in new_ids]
            if stale:
                self.collection.delete(ids=stale)
            if chunks:
                self.collection.upsert(
                    ids=[c.rule_id for c in chunks],
                    documents=[f"{c.section}: {c.text}" for c in chunks],
                    metadatas=[{"rule_id": c.rule_id, "section": c.section} for c in chunks],
                )
            self.chunks, self.by_id, self._fp = chunks, {c.rule_id: c for c in chunks}, fp
            self.loaded_at = time.strftime("%d %b %Y, %I:%M %p")
        return True

    def search(self, query: str, k: int = 4, section_prefix: Optional[str] = None) -> List[dict]:
        """Semantic search. Returns the k most relevant rules with a similarity score."""
        self.refresh()
        if not self.chunks or not query.strip():
            return []
        res = self.collection.query(query_texts=[query], n_results=min(len(self.chunks), k * 3 if section_prefix else k))
        hits = []
        for rid, dist in zip(res["ids"][0], res["distances"][0]):
            c = self.by_id.get(rid)
            if c is None or (section_prefix and not c.section.startswith(section_prefix)):
                continue
            hits.append({"rule_id": rid, "section": c.section, "text": c.text,
                         "score": round(1 - dist, 3)})
        return hits[:k]

    def get_rule(self, rule_id: str) -> Optional[PolicyChunk]:
        """Exact lookup by rule ID, used to quote a rule word for word."""
        self.refresh()
        return self.by_id.get(rule_id)

    def cite(self, rule_ids: List[str]) -> List[str]:
        self.refresh()
        return [self.by_id[r].as_citation() for r in dict.fromkeys(rule_ids) if r in self.by_id]

    def added_rules(self) -> List[PolicyChunk]:
        """Rules that came from policy update files or have no code in policy.md."""
        self.refresh()
        return [c for c in self.chunks if c.rule_id.startswith("UPD-") or ".A" in c.rule_id]


@lru_cache(maxsize=None)
def get_policy_rag() -> PolicyRAG:
    """One shared index per process; it refreshes itself when policy files change.
    Set COOLTECH_CHROMA_DIR to keep it on disk."""
    return PolicyRAG(persist_dir=os.getenv("COOLTECH_CHROMA_DIR"))


def save_policy_update(text: str, author: str = "admin", title: str = "") -> Path:
    """Write a new policy update file. The index picks it up on its next lookup."""
    d = updates_dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "_", (title or "update").lower()).strip("_")[:30] or "update"
    p = d / f"{stamp}_{slug}.md"
    head = f"## {title.strip() or 'Policy update'}\n\n_Added by {author} on {time.strftime('%d %b %Y')}_\n\n"
    p.write_text(head + text.strip() + "\n", encoding="utf-8")
    return p


def queries_for_request(buyer_request: dict) -> List[str]:
    """Turn a parsed buyer request into policy questions for the Strategist."""
    q = []
    disc = buyer_request.get("requested_discount_pct") or 0
    if disc:
        q.append(f"maximum equipment discount authority {disc}% off list price")
    terms = buyer_request.get("payment_terms_days") or 30
    if terms > 30:
        q.append(f"payment terms Net {terms} allowed")
    if buyer_request.get("wants_amc_years"):
        q.append(f"{buyer_request['wants_amc_years']} year AMC discount maintenance contract")
    if buyer_request.get("competitor_claims"):
        q.append("competitor claim quote match discount")
    q.append("blended margin bundle AMC spares minimum")
    if buyer_request.get("raw_text"):
        q.append(str(buyer_request["raw_text"])[:300])   # lets new plain-English rules match the actual ask
    return q


def retrieve_policy_node(state: dict) -> dict:
    """LangGraph node: fetch the rules relevant to this request into state."""
    rag = get_policy_rag()
    seen, context = set(), []
    for q in queries_for_request(state.get("buyer_request") or {}):
        for hit in rag.search(q, k=3):
            if hit["rule_id"] not in seen:
                seen.add(hit["rule_id"])
                context.append(hit)
    return {
        "policy_context": context,
        "audit_log": [{"agent": "policy_rag", "event": "retrieved",
                       "rule_ids": [h["rule_id"] for h in context]}],
    }
