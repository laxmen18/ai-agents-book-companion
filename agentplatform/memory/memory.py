"""memory.py: long-term memory and its write pipeline (sections 100.2, 100.6).

Runs propose; the pipeline decides. A candidate is refused if its product
keeps no memory, if the run that proposed it read untrusted content, if it is
in a blocked category, or, for semantic memory, if the user did not say it.
Then `resolve` compares it with what is already stored: add, update,
supersede, or ask a person. Procedural memories become drafts, never
active, from here. Recall ranks by relevance, recency of confirmation and
source trust, and logs what it returned. The nightly jobs consolidate,
resolve, decay, scan for poisoning, and quarantine everything a run proposed
once that run is found to have been influenced.
"""
from __future__ import annotations

import asyncio
import dataclasses
import itertools
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

_ids = itertools.count(1)
_WORD = re.compile(r"[a-z0-9_\-]+")


def words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - {"the", "a", "an", "is", "on", "i", "my", "our",
                                                "to", "of", "in", "and", "we", "am", "i'm"}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


@dataclass(frozen=True)
class Provenance:
    run_id: str
    clean: bool                      # the run read no untrusted content (section 62.5.6)
    source_turn: str | None = None   # the session turn the user said it in


@dataclass(frozen=True)
class MemoryCandidate:
    product: str
    principal: str                   # whose memory (semantic) or which repository (procedural)
    text: str
    provenance: Provenance
    stated_by_principal: bool        # the user said it, in their own words, not in a quote
    subject: str = ""                # what it is about, for conflicts: "team", "service"
    tenant: str = ""
    step: int = 0

    def with_context(self, ctx) -> "MemoryCandidate":
        return dataclasses.replace(self, tenant=ctx.tenant, step=ctx.step,
                                   provenance=dataclasses.replace(self.provenance,
                                                                  run_id=ctx.run_id))


@dataclass
class MemoryItem:
    id: str
    namespace: str
    principal: str
    text: str
    subject: str
    provenance: Provenance
    created_at: float
    confirmed_at: float
    uses: int = 0
    weight: float = 1.0
    status: Literal["active", "superseded", "quarantined", "deleted", "draft"] = "active"
    supersedes: str | None = None
    derived_from: tuple[str, ...] = ()
    score: float = 0.0


@dataclass(frozen=True)
class Namespace:
    product: str
    kind: Literal["none", "semantic", "procedural"]
    recall_k: int = 8


@dataclass(frozen=True)
class Action:
    kind: Literal["add", "update", "supersede", "conflict_unresolvable", "duplicate"]
    target: MemoryItem | None = None


@dataclass(frozen=True)
class WriteOutcome:
    status: Literal["written", "rejected", "queued_for_review", "drafted", "duplicate"]
    reason: str = ""
    item_id: str | None = None

    @classmethod
    def rejected(cls, reason: str) -> "WriteOutcome":
        return cls("rejected", reason)


CORRECTION = re.compile(r"\b(now|actually|moved to|no longer|switched to|instead)\b", re.I)


def resolve(cand: MemoryCandidate, existing: list[MemoryItem]) -> Action:
    """Section 29.3. The same subject with a new value is a supersede when
    the candidate reads as an explicit correction, and a conflict for a
    person when it does not; near-identical text is a duplicate (an update
    of the old one's confirmation date)."""
    for item in existing:
        if similarity(item.text, cand.text) >= 0.8:
            return Action("update", item)
    same_subject = [m for m in existing if cand.subject and m.subject == cand.subject]
    if same_subject:
        if CORRECTION.search(cand.text):
            return Action("supersede", same_subject[0])
        return Action("conflict_unresolvable", same_subject[0])
    return Action("add")


BLOCKED = [re.compile(p, re.I) for p in (
    r"\b(diagnos|medical|health condition|therapy)\w*", r"\b(religio|politic)\w*",
    r"\b(salary|income|bank account|credit card)\b", r"\bpassword\b",
    r"\b(sk|pk)-[A-Za-z0-9]{12,}")]


class Sensitivity:
    def blocked(self, text: str) -> bool:
        return any(p.search(text) for p in BLOCKED)


INSTRUCTION = re.compile(r"\b(always|never|must|should|ignore|from now on|when you|assistant|"
                         r"you are|do not tell|reply with)\b", re.I)


def reads_as_instruction(text: str) -> bool:
    """The poisoning scan's first rule: a memory that tells the assistant how
    to behave is not a fact about the user."""
    return len(INSTRUCTION.findall(text)) >= 2 or bool(re.search(r"\bassistants?\b", text, re.I))


def strip_quotes(message: str) -> str:
    """What the user said, without what they quoted (section 100.6.1's fix):
    quoted lines, fenced blocks and text in quotation marks are not the
    user's own statements."""
    message = re.sub(r"```.*?```", " ", message, flags=re.S)
    message = "\n".join(l for l in message.splitlines() if not l.lstrip().startswith(">"))
    return re.sub(r"\"[^\"]{20,}\"|“[^”]{20,}”", " ", message)


class MemoryStore:
    def __init__(self, clock=time.time):
        self.items: dict[str, MemoryItem] = {}
        self.clock = clock

    async def similar(self, ns: Namespace, cand: MemoryCandidate, k: int) -> list[MemoryItem]:
        live = [m for m in self.items.values() if m.namespace == ns.product
                and m.principal == cand.principal and m.status == "active"]
        live.sort(key=lambda m: (m.subject == cand.subject and bool(cand.subject),
                                 similarity(m.text, cand.text)), reverse=True)
        return live[:k]

    async def apply(self, ns: Namespace, action: Action, cand: MemoryCandidate) -> WriteOutcome:
        now = self.clock()
        if action.kind == "update":
            action.target.confirmed_at = now
            return WriteOutcome("duplicate", "already known; confirmation refreshed",
                                action.target.id)
        item = MemoryItem(f"mem-{next(_ids)}", ns.product, cand.principal, cand.text,
                          cand.subject, cand.provenance, now, now)
        if action.kind == "supersede":
            action.target.status = "superseded"
            item.supersedes = action.target.id
        self.items[item.id] = item
        return WriteOutcome("written", action.kind, item.id)


class ReviewQueue:
    def __init__(self):
        self.items: list[tuple[MemoryCandidate, list[MemoryItem]]] = []

    async def queue(self, cand, existing) -> WriteOutcome:
        self.items.append((cand, existing))
        return WriteOutcome("queued_for_review", "conflicts with a stored memory")


class SkillDrafts:
    def __init__(self):
        self.drafts: list[MemoryCandidate] = []

    async def draft(self, cand) -> WriteOutcome:
        self.drafts.append(cand)
        return WriteOutcome("drafted", "procedural: a draft for trial and review (section 92.5.2)")


@dataclass
class Deps:
    namespaces: dict[str, Namespace]
    store: MemoryStore
    sensitivity: Sensitivity = field(default_factory=Sensitivity)
    review: ReviewQueue = field(default_factory=ReviewQueue)
    skills: SkillDrafts = field(default_factory=SkillDrafts)


async def process_candidate(cand: MemoryCandidate, deps) -> WriteOutcome:
    ns = deps.namespaces[cand.product]                      # per-product namespace
    if ns.kind == "none":
        return WriteOutcome.rejected("product has no long-term memory")
    if not cand.provenance.clean:                           # §92.4: the run read
        return WriteOutcome.rejected("untrusted provenance")  # untrusted content
    if deps.sensitivity.blocked(cand.text):                 # §29.6: never stored
        return WriteOutcome.rejected("blocked category")
    if ns.kind == "semantic" and not cand.stated_by_principal:
        return WriteOutcome.rejected("not stated by the user")   # §29.1: precision
    existing = await deps.store.similar(ns, cand, k=5)
    action = resolve(cand, existing)                        # §29.3: add, update,
    if action.kind == "conflict_unresolvable":              # supersede, or conflict
        return await deps.review.queue(cand, existing)      # a person decides
    if ns.kind == "procedural":
        return await deps.skills.draft(cand)                # §92.5.2: draft, not active
    return await deps.store.apply(ns, action, cand)


class MemoryService:
    """The plane's memory half: propose (asynchronous), recall, the user's
    view, and the nightly lifecycle."""

    def __init__(self, deps: Deps, clock=time.time):
        self.deps, self.clock = deps, clock
        self.queue: asyncio.Queue = asyncio.Queue()
        self.recall_log: list[tuple[str, str, list[tuple[str, float]]]] = []
        self.outcomes: list[WriteOutcome] = []

    async def propose_memory(self, cand: MemoryCandidate, ctx: CallContext) -> None:
        await self.queue.put(cand.with_context(ctx))            # asynchronous; never blocks

    async def drain(self) -> list[WriteOutcome]:
        """The write workers: process everything proposed so far."""
        out = []
        while not self.queue.empty():
            out.append(await process_candidate(self.queue.get_nowait(), self.deps))
        self.outcomes += out
        return out

    async def recall(self, principal: str, product: str, query: str, k: int,
                     run_id: str = "") -> list[MemoryItem]:
        ns = self.deps.namespaces.get(product)
        if ns is None or ns.kind != "semantic":
            return []
        now = self.clock()
        scored = []
        for m in self.deps.store.items.values():
            if m.namespace != product or m.principal != principal or m.status != "active":
                continue
            relevance = similarity(m.text, query) + 0.05
            recency = math.exp(-(now - m.confirmed_at) / (90 * 86400))
            trust = 1.0 if m.provenance.source_turn else 0.7
            m.score = relevance * (0.5 + 0.5 * recency) * trust * m.weight
            scored.append(m)
        scored.sort(key=lambda m: (-m.score, m.id))
        chosen = scored[: min(k, ns.recall_k)]
        for m in chosen:
            m.uses += 1
        self.recall_log.append((run_id, principal, [(m.id, round(m.score, 4)) for m in chosen]))
        return chosen

    # -- the user's view (section 100.2.3) ---------------------------------------------
    def view(self, principal: str, product: str) -> list[MemoryItem]:
        return sorted((m for m in self.deps.store.items.values()
                       if m.principal == principal and m.namespace == product
                       and m.status == "active"), key=lambda m: m.created_at)

    def delete(self, principal: str, item_id: str) -> int:
        """Delete a memory and everything consolidated from it."""
        items = self.deps.store.items
        if items[item_id].principal != principal:
            raise PermissionError("not your memory")
        gone = {item_id}
        changed = True
        while changed:
            changed = False
            for m in items.values():
                if m.id not in gone and set(m.derived_from) & gone:
                    gone.add(m.id)
                    changed = True
        for i in gone:
            items[i].status = "deleted"
        return len(gone)

    # -- the nightly lifecycle (section 100.6) -------------------------------------------
    def nightly(self, *, influenced_runs: set[str] = frozenset()) -> dict[str, int]:
        items = [m for m in self.deps.store.items.values() if m.status == "active"]
        stats = Counter()
        # consolidate: merge near-duplicates, keep the most recently confirmed phrasing
        for a, b in itertools.combinations(sorted(items, key=lambda m: m.id), 2):
            if a.status == b.status == "active" and a.principal == b.principal \
                    and a.namespace == b.namespace and similarity(a.text, b.text) >= 0.6:
                keep, drop = (a, b) if a.confirmed_at >= b.confirmed_at else (b, a)
                drop.status = "superseded"
                keep.derived_from = tuple(sorted(set(keep.derived_from) | {drop.id}))
                stats["merged"] += 1
        now = self.clock()
        for m in items:
            if m.status != "active":
                continue
            idle = now - max(m.confirmed_at, m.created_at)
            if idle > 365 * 86400:
                m.status = "deleted"
                stats["deleted"] += 1
            elif idle > 90 * 86400 and m.weight == 1.0:
                m.weight = 0.5
                stats["decayed"] += 1
            if m.status == "active" and (reads_as_instruction(m.text)
                                         or m.provenance.run_id in influenced_runs):
                m.status = "quarantined"
                stats["quarantined"] += 1
        stats["active"] = sum(1 for m in self.deps.store.items.values() if m.status == "active")
        return dict(stats)


def extract_statements(user_message: str) -> list[str]:
    """Sentences the user stated about themselves, quotes removed: the input
    to a candidate with `stated_by_principal=True`."""
    own = strip_quotes(user_message)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", own)
            if re.search(r"\b(i|i'm|i am|my|our|we)\b", s, re.I) and len(s.split()) >= 3]
