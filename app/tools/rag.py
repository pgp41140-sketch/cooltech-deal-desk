"""RAG over policy.md using ChromaDB.

How it works:
1. policy.md is split into one chunk per rule (POL-x.y), tagged with its section.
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
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

from app.tools.data_loader import policy_path

RULE_RE = re.compile(r"^- \*\*(POL-\d+\.\d+)\*\*\s+(.*)$")
SECTION_RE = re.compile(r"^## (\d+)\. (.+)$")
COLLECTION = "cooltech_policy"


@dataclass
class PolicyChunk:
    rule_id: str
    section: str
    text: str

    def as_citation(self) -> str:
        return f"[{self.rule_id}] {self.text}"


def parse_policy(path: Path | str | None = None) -> List[PolicyChunk]:
    """Split policy.md into one chunk per rule ID."""
    chunks: List[PolicyChunk] = []
    section = ""
    for line in Path(path or policy_path()).read_text(encoding="utf-8").splitlines():
        if m := SECTION_RE.match(line.strip()):
            section = f"{m.group(1)}. {m.group(2)}"
        elif m := RULE_RE.match(line.strip()):
            chunks.append(PolicyChunk(m.group(1), section, m.group(2).strip()))
    return chunks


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
        self.chunks = parse_policy(policy_file)
        self.by_id: Dict[str, PolicyChunk] = {c.rule_id: c for c in self.chunks}
        client = chromadb.PersistentClient(path=persist_dir) if persist_dir else chromadb.EphemeralClient()
        ef = _embedding_function(embeddings)
        name = f"{COLLECTION}_{ef.name()}".replace("-", "_")
        self.collection = client.get_or_create_collection(name, embedding_function=ef,
                                                          metadata={"hnsw:space": "cosine"})
        # upsert = re-running after editing policy.md refreshes the index
        self.collection.upsert(
            ids=[c.rule_id for c in self.chunks],
            documents=[f"{c.section}: {c.text}" for c in self.chunks],
            metadatas=[{"rule_id": c.rule_id, "section": c.section} for c in self.chunks],
        )

    def search(self, query: str, k: int = 4, section_prefix: Optional[str] = None) -> List[dict]:
        """Semantic search. Returns the k most relevant rules with a similarity score."""
        res = self.collection.query(query_texts=[query], n_results=min(len(self.chunks), k * 3 if section_prefix else k))
        hits = []
        for rid, dist in zip(res["ids"][0], res["distances"][0]):
            c = self.by_id[rid]
            if section_prefix and not c.section.startswith(section_prefix):
                continue
            hits.append({"rule_id": rid, "section": c.section, "text": c.text,
                         "score": round(1 - dist, 3)})
        return hits[:k]

    def get_rule(self, rule_id: str) -> Optional[PolicyChunk]:
        """Exact lookup by rule ID, used to quote a rule word for word."""
        return self.by_id.get(rule_id)

    def cite(self, rule_ids: List[str]) -> List[str]:
        return [self.by_id[r].as_citation() for r in dict.fromkeys(rule_ids) if r in self.by_id]


@lru_cache(maxsize=None)
def get_policy_rag() -> PolicyRAG:
    """One shared index per process. Set COOLTECH_CHROMA_DIR to keep it on disk."""
    return PolicyRAG(persist_dir=os.getenv("COOLTECH_CHROMA_DIR"))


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
