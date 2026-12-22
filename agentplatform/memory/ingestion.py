"""ingestion.py: keeping corpora current and correctly permissioned (100.4).

Connectors pull from sources and write a heartbeat with their cursor and
the age of the newest document indexed; freshness is measured against each
corpus's objective. Deletes and restrictions propagate as tombstones, and a
weekly reconciliation removes anything the source no longer lists. A change
of embedder or chunking is a blue/green reindex: build green beside blue,
evaluate both per slice, and move the read alias only if green is at least
as good overall and no slice is worse by more than its noise.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from agentplatform.memory.retrieval import Corpus, Passage


@dataclass(frozen=True)
class SourceDoc:
    doc_id: str
    uri: str
    text: str
    acl: frozenset[str]
    tags: frozenset[str]
    updated_at: float
    deleted: bool = False


def chunk(doc: SourceDoc, *, by: str = "paragraph", max_words: int = 120) -> list[Passage]:
    """Per-corpus chunking (section 100.3): runbooks by step, tickets per
    comment with the title prepended, everything else by paragraph."""
    if by == "step":
        parts = [p for p in doc.text.split("\n") if p.strip()]
    elif by == "comment":
        title, *comments = doc.text.split("\n---\n")
        parts = [f"{title}\n{c}" for c in comments] or [title]
    else:
        parts, cur = [], []
        for para in doc.text.split("\n\n"):
            cur.append(para)
            if sum(len(p.split()) for p in cur) >= max_words:
                parts.append("\n\n".join(cur))
                cur = []
        if cur:
            parts.append("\n\n".join(cur))
    return [Passage(f"{doc.doc_id}#{i}", doc.doc_id, doc.uri, text, doc.acl, doc.tags,
                    doc.updated_at) for i, text in enumerate(parts)]


@dataclass
class Heartbeat:
    corpus: str
    at: float
    cursor: str
    newest_indexed: float


@dataclass
class Connector:
    corpus: str
    slo_s: float
    chunk_by: str = "paragraph"
    heartbeats: list[Heartbeat] = field(default_factory=list)


class Ingestion:
    def __init__(self, corpora: dict[str, Corpus], acl_service, clock=time.time):
        self.corpora, self.acl, self.clock = corpora, acl_service, clock
        self.connectors: dict[str, Connector] = {}
        self.alerts: list[str] = []

    def add_connector(self, c: Connector) -> None:
        self.connectors[c.corpus] = c

    def sync(self, corpus: str, changes: Iterable[SourceDoc], cursor: str) -> int:
        conn, idx = self.connectors[corpus], self.corpora[corpus]
        n, newest = 0, 0.0
        for d in changes:
            idx.remove_doc(d.doc_id)
            if d.deleted:                                      # a tombstone
                self.acl.current.pop(d.doc_id, None)
                continue
            for p in chunk(d, by=conn.chunk_by):
                idx.add(p)
            self.acl.current[d.doc_id] = d.acl
            newest = max(newest, d.updated_at)
            n += 1
        prev = conn.heartbeats[-1].newest_indexed if conn.heartbeats else 0.0
        conn.heartbeats.append(Heartbeat(corpus, self.clock(), cursor, max(prev, newest)))
        return n

    def restrict(self, doc_id: str, acl: frozenset[str]) -> None:
        """A source changed who may read a document: the recheck sees it at once;
        the index copy follows on the next sync."""
        self.acl.current[doc_id] = acl

    def freshness(self, source_latest: dict[str, float]) -> dict[str, float]:
        """Lag per corpus: newest change at the source minus newest indexed, or the
        time since the last heartbeat if the connector has gone quiet."""
        out = {}
        for name, conn in self.connectors.items():
            hb = conn.heartbeats[-1] if conn.heartbeats else None
            quiet = self.clock() - hb.at if hb else math.inf
            behind = source_latest.get(name, 0.0) - (hb.newest_indexed if hb else 0.0)
            lag = max(quiet, behind)
            out[name] = lag
            if lag > conn.slo_s:
                self.alerts.append(f"{name}: lag {lag:.0f}s over its {conn.slo_s:.0f}s objective")
        return out

    def reconcile(self, corpus: str, source_listing: set[str]) -> list[str]:
        """The weekly cross-check: remove what the source no longer has."""
        idx = self.corpora[corpus]
        stale = sorted({p.doc_id for p in idx.passages()} - source_listing)
        for d in stale:
            idx.remove_doc(d)
            self.acl.current.pop(d, None)
        return stale


@dataclass(frozen=True)
class SliceResult:
    name: str
    share: float
    blue: float
    green: float
    n: int

    def noise(self) -> float:
        """Half-width of a 95% interval on a proportion near these values."""
        p = (self.blue + self.green) / 2
        return 1.96 * math.sqrt(max(p * (1 - p), 1e-9) / max(self.n, 1))


class Aliases(dict):
    """`corpora[name]` resolves through the read alias; `switch` moves it."""

    def __init__(self):
        super().__init__()
        self.colors: dict[str, dict[str, Corpus]] = {}
        self.live: dict[str, str] = {}

    def install(self, name: str, color: str, corpus: Corpus) -> None:
        self.colors.setdefault(name, {})[color] = corpus
        if name not in self.live:
            self.switch(name, color)

    def switch(self, name: str, color: str) -> None:
        self.live[name] = color
        super().__setitem__(name, self.colors[name][color])


def recall_at(retrieve: Callable[[str], list[Passage]], labeled: list[tuple[str, set[str]]],
              k: int = 10) -> float:
    hits = sum(len({p.doc_id for p in retrieve(q)[:k]} & want) / len(want) for q, want in labeled)
    return hits / len(labeled) if labeled else 0.0


def decide_switch(slices: list[SliceResult]) -> tuple[bool, str]:
    """Section 100.4.1, step 3: better overall, and no slice worse by more
    than the noise on its own sample."""
    overall_b = sum(s.share * s.blue for s in slices)
    overall_g = sum(s.share * s.green for s in slices)
    if overall_g < overall_b:
        return False, f"green worse overall ({overall_g:.2f} < {overall_b:.2f})"
    for s in slices:
        if s.blue - s.green > s.noise():
            return False, f"slice {s.name!r} regressed by {s.blue - s.green:.2f}"
    return True, f"green {overall_g:.2f} against blue {overall_b:.2f}"
