"""retrieval.py: one retrieval API over six corpora (sections 100.3, 100.4).

Lexical (BM25) and vector search run together, each filtered by the
principal's access before it takes a candidate place; the lists are fused
by reciprocal rank; a reranker sharpens the top; and every passage is
checked against the current access list once more before it is returned,
because the index's copy of permissions may be minutes old.

The embedder is a hashing embedder (word and character-trigram features into
a fixed-size vector), and the reranker scores term overlap with position
weighting: both stand-ins with the real interfaces, so the pipeline, the
permission rules and the caches can be tested without a model.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

_WORD = re.compile(r"[A-Za-z0-9_]+")
DIM = 512


def terms(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


def embed(text: str, embedder: str = "hash-v1") -> list[float]:
    """A deterministic embedding: hashed word and character-trigram features.
    `embedder` names the model; changing it changes every vector (100.4)."""
    v = [0.0] * DIM
    for w in terms(text):
        feats = [w] + [w[i:i + 3] for i in range(max(1, len(w) - 2))]
        for f in feats:
            h = int(hashlib.blake2b(f"{embedder}:{f}".encode(), digest_size=8).hexdigest(), 16)
            v[h % DIM] += 1.0 if (h >> 9) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass(frozen=True)
class Passage:
    id: str                          # chunk id
    doc_id: str
    uri: str
    text: str
    acl: frozenset[str]              # principals or groups that may read the document
    acl_tags: frozenset[str]         # the permission a reader needs, e.g. "corpus:postmortems:read"
    updated_at: float
    score: float = 0.0
    envelope: dict = field(default_factory=dict)

    def with_envelope(self, **env) -> "Passage":
        return dataclasses.replace(self, envelope=dict(env))

    def scored(self, s: float) -> "Passage":
        return dataclasses.replace(self, score=s)


class Bm25:
    def __init__(self, k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs: dict[str, Passage] = {}
        self.tf: dict[str, Counter] = {}
        self.df: Counter = Counter()

    def add(self, p: Passage) -> None:
        if p.id in self.docs:
            self.remove(p.id)
        self.docs[p.id] = p
        self.tf[p.id] = Counter(terms(p.text))
        self.df.update(set(self.tf[p.id]))

    def remove(self, pid: str) -> None:
        if pid in self.docs:
            self.df.subtract(set(self.tf[pid]))
            del self.docs[pid], self.tf[pid]

    async def search(self, query: str, k: int, acl: frozenset[str]) -> list[Passage]:
        n = len(self.docs) or 1
        avg = sum(sum(c.values()) for c in self.tf.values()) / n
        out = []
        for pid, p in self.docs.items():
            if not (p.acl & acl):
                continue                                   # pre-filtered: never takes a place
            tf, dl = self.tf[pid], sum(self.tf[pid].values())
            s = 0.0
            for w in set(terms(query)):
                if w in tf:
                    idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    s += idf * tf[w] * (self.k1 + 1) / (tf[w] + self.k1 * (1 - self.b + self.b * dl / avg))
            if s > 0:
                out.append(p.scored(s))
        return sorted(out, key=lambda p: (-p.score, p.id))[:k]


class Vectors:
    def __init__(self, embedder: str):
        self.embedder = embedder
        self.docs: dict[str, tuple[Passage, list[float]]] = {}

    def add(self, p: Passage) -> None:
        self.docs[p.id] = (p, embed(p.text, self.embedder))

    def remove(self, pid: str) -> None:
        self.docs.pop(pid, None)

    async def search(self, qv: list[float], k: int, acl: frozenset[str]) -> list[Passage]:
        out = [p.scored(cosine(qv, v)) for p, v in self.docs.values() if p.acl & acl]
        return sorted(out, key=lambda p: (-p.score, p.id))[:k]


@dataclass
class Corpus:
    name: str
    embedder: str = "hash-v1"
    candidates: int = 40
    rerank_depth: int = 40
    bm25: Bm25 = field(default_factory=Bm25)
    vectors: Vectors | None = None

    def __post_init__(self):
        self.vectors = self.vectors or Vectors(self.embedder)

    def add(self, p: Passage) -> None:
        self.bm25.add(p)
        self.vectors.add(p)

    def remove_doc(self, doc_id: str) -> int:
        gone = [pid for pid, p in self.bm25.docs.items() if p.doc_id == doc_id]
        for pid in gone:
            self.bm25.remove(pid)
            self.vectors.remove(pid)
        return len(gone)

    def passages(self) -> list[Passage]:
        return list(self.bm25.docs.values())


def rrf(lists: list[list[Passage]], k_rrf: int = 60) -> list[Passage]:
    """Reciprocal rank fusion (section 47.5): each list votes 1/(k + rank)."""
    score: dict[str, float] = defaultdict(float)
    best: dict[str, Passage] = {}
    for ranked in lists:
        for rank, p in enumerate(ranked, 1):
            score[p.id] += 1.0 / (k_rrf + rank)
            best.setdefault(p.id, p)
    return [best[i].scored(s) for i, s in sorted(score.items(), key=lambda x: (-x[1], x[0]))]


class Reranker:
    """A cross-encoder's interface: score (query, passage) pairs. The cache key
    is a bucket of similar queries plus a hash of the passage's content, so
    differently worded questions can share a score (section 100.3.1)."""

    def __init__(self):
        self.cache: dict[tuple[str, str], float] = {}
        self.hits = self.misses = 0

    @staticmethod
    def bucket(query: str) -> str:
        return " ".join(sorted(set(terms(query)) - {"how", "what", "the", "do", "i", "a", "is",
                                                     "does", "to", "of", "in"}))

    async def rank(self, query: str, passages: list[Passage]) -> list[Passage]:
        q = set(terms(query))
        out = []
        for p in passages:
            key = (self.bucket(query), hashlib.sha256(p.text.encode()).hexdigest()[:16])
            if key in self.cache:
                self.hits += 1
                s = self.cache[key]
            else:
                self.misses += 1
                t = terms(p.text)
                pos = [i for i, w in enumerate(t) if w in q]
                s = (len(q & set(t)) / (len(q) or 1)) + (0.5 / (1 + pos[0]) if pos else 0)
                self.cache[key] = s
            out.append(p.scored(s + 0.001 * p.score))
        return sorted(out, key=lambda p: (-p.score, p.id))


class AclService:
    """Groups resolved now (cached briefly); a passage rechecked against the
    source's current access list, not the index's copy."""

    def __init__(self, groups: dict[str, set[str]] | None = None, ttl_s: float = 60.0,
                 clock=time.monotonic):
        self.groups = defaultdict(set, {k: set(v) for k, v in (groups or {}).items()})
        self.current: dict[str, frozenset[str]] = {}     # doc_id -> ACL at the source, now
        self.ttl_s, self.clock = ttl_s, clock
        self._cache: dict[str, tuple[float, frozenset[str]]] = {}
        self.dropped = 0

    async def principals_for(self, principal: str) -> frozenset[str]:
        hit = self._cache.get(principal)
        if hit and self.clock() - hit[0] < self.ttl_s:
            return hit[1]
        acl = frozenset({principal} | self.groups[principal])
        self._cache[principal] = (self.clock(), acl)
        return acl

    async def recheck(self, p: Passage, acl: frozenset[str]) -> bool:
        ok = bool(self.current.get(p.doc_id, p.acl) & acl)
        if not ok:
            self.dropped += 1
        return ok


class RetrievalService:
    def __init__(self, corpora: dict[str, Corpus], acl: AclService, reranker: Reranker):
        self.corpora, self.acl, self.reranker = corpora, acl, reranker

    async def retrieve(self, principal: str, corpus: str, query: str,
                       k: int) -> list[Passage]:
        c = self.corpora[corpus]
        acl = await self.acl.principals_for(principal)         # groups, resolved now
        lexical, dense = await asyncio.gather(
            c.bm25.search(query, k=c.candidates, acl=acl),     # pre-filtered by ACL
            c.vectors.search(embed(query, c.embedder), k=c.candidates, acl=acl))
        fused = rrf([lexical, dense], k_rrf=60)[:c.rerank_depth]     # §47.5
        reranked = await self.reranker.rank(query, fused)            # §47.6, cached
        passages = [p for p in reranked if await self.acl.recheck(p, acl)][:k]  # §46.5.2
        return [p.with_envelope(source=p.uri, updated_at=p.updated_at,       # §48.2.1
                                perm_tags=p.acl_tags, score=p.score)
                for p in passages]
