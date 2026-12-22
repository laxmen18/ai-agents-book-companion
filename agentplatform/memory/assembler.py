"""assembler.py: the context assembler, a library in the kernel (section 100.5).

It builds each step's request from the run state and what the memory plane
returns, in one fixed order, so the provider's prefix cache applies:

    system  |  session (summary, then turns)  |  memories  ||  pinned facts,
    passages, the run's own messages  |  notes (budget, staleness)

The `||` is the cache boundary: everything before it is the same on every
step of a run. Each run keeps the assembler version it started with
(`ASSEMBLERS[rs.assembler_version]`), so a deploy never changes the prompt
of a run in progress. Content tagged with a permission the run's principal
no longer holds is dropped, with a note saying so (section 99.4.1).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from agentplatform.memory.session import WITHHELD, SessionView, tokens
from agentplatform.observe.spans import Span
from agentplatform.types import Message, ModelRequest, TraceContext

DROPPED_NOTE = ("Some material retrieved earlier in this run is no longer available to the "
                "person you are acting for and has been removed. Do not rely on it.")


@dataclass(frozen=True)
class Sources:
    session: SessionView | None
    memories: list
    passages: list
    tools: list[dict]
    pinned: list[str]
    notes: list[str]
    history: list[Message] = field(default_factory=list)
    instructions: str = ""


@dataclass(frozen=True)
class Assembled:
    request: ModelRequest
    fingerprint: str                       # hash of the stable prefix (section 71.1.1)
    segments: dict[str, int]               # tokens per segment
    dropped: tuple[str, ...]               # what was removed, and why


@dataclass(frozen=True)
class NotHeld:
    """The permissions a principal lacks: content tagged with any is dropped."""
    held: frozenset[str]

    def covers(self, tags) -> bool:
        return bool(set(tags) - self.held)


def missing_permissions(principal: str, capability) -> NotHeld:
    return NotHeld(frozenset(capability.permissions) if capability else frozenset())


class AssemblerV1:
    version = "v1"
    max_output = 2048

    def assemble(self, rs, *, window: int, sources: Sources, drop_tags: NotHeld) -> Assembled:
        dropped: list[str] = []
        system = sources.instructions or f"You are the {getattr(rs, 'agent', '') or 'platform'} agent."
        prefix = [Message("system", system)]
        seg = {"system": tokens(system)}
        if sources.session:
            s = sources.session
            if s.summary and s.summary != WITHHELD:
                prefix.append(Message("user", f"[Conversation so far, summarised]\n{s.summary}"))
            for t in s.turns:
                content = t.content
                if drop_tags.covers(t.perm_tags):            # a later reader without the tag
                    content = WITHHELD
                    dropped.append(f"session turn {t.turn}: permission lapsed")
                prefix.append(Message("user" if t.role == "user" else "assistant", content))
            seg["session"] = s.segment_tokens()
            if s.withheld:
                dropped.append(f"session: {s.withheld} turn(s) withheld")
        if sources.memories:
            text = "\n".join(f"- {m.text}" for m in sources.memories)
            prefix.append(Message("user", f"[What you remember about this user]\n{text}"))
            seg["memories"] = tokens(text)
        prefix_end = len(prefix)

        body: list[Message] = []
        if sources.pinned:
            body.append(Message("user", "[Facts established in this conversation; do not "
                                        "contradict them]\n" + "\n".join(sources.pinned)))
        kept_passages = []
        for p in sources.passages:
            if drop_tags.covers(p.acl_tags):
                dropped.append(f"passage {p.id}: permission lapsed")
                continue
            kept_passages.append(p)
        if kept_passages:
            body.append(Message("user", "[Retrieved passages]\n" + "\n\n".join(
                f"({p.envelope.get('source', p.uri)}, updated {p.updated_at:.0f}) {p.text}"
                for p in kept_passages)))
            seg["passages"] = sum(tokens(p.text) for p in kept_passages)
        history = []
        for m in sources.history:
            tags = getattr(m, "perm_tags", None)
            if tags and drop_tags.covers(tags):
                dropped.append("tool result: permission lapsed")
                history.append(Message(m.role, "[removed: no longer available to this user]",
                                       m.tool_calls, m.tool_call_id))
                continue
            history.append(m)
        body += history
        notes = list(sources.notes) + ([DROPPED_NOTE] if dropped else [])
        if notes:
            body.append(Message("user", "[Runtime notes]\n" + "\n".join(notes)))
        seg["history"] = sum(tokens(m.content or "") for m in history)

        budget = window - self.max_output
        total = sum(seg.values()) + sum(tokens(json.dumps(t)) for t in sources.tools)
        while total > budget and kept_passages:                  # passages go first
            p = kept_passages.pop()
            total -= tokens(p.text)
            dropped.append(f"passage {p.id}: over budget")
        if total > budget:
            raise ValueError(f"context over budget: {total} > {budget} tokens (section 30.2)")
        tools = tuple(sorted(sources.tools, key=lambda t: t["name"]))
        req = ModelRequest(messages=tuple(prefix + body), tools=tools,
                           max_output=self.max_output, prefix_end=prefix_end)
        fp = hashlib.sha256(json.dumps([[m.role, m.content] for m in prefix] +
                                       [t["name"] for t in tools]).encode()).hexdigest()[:16]
        return Assembled(req, fp, seg, tuple(dropped))


ASSEMBLERS = {"v1": AssemblerV1()}
CURRENT = "v1"                 # what a run starting now is pinned to


async def prefetch_for_step(ctx, memory) -> list:
    """Retrieval only when the plan or the model asks (section 48.5): the run
    context carries the queries; a product may prefetch on its first step."""
    wanted = list(getattr(ctx, "retrieve", []) or [])
    rs = ctx.state
    if rs.step == 0:
        wanted += [(c, rs.goal) for c in getattr(ctx.config, "prefetch", ())]
    out = []
    for corpus, query in wanted:
        out += await memory.retrieve(rs.principal, corpus, query, k=4)
    if hasattr(ctx, "retrieve"):
        ctx.retrieve = []
    return out


def context_span(out: Assembled, call_ctx) -> Span:
    trace = call_ctx.trace if call_ctx else TraceContext.new()
    return Span(name="context.assemble", trace_id=trace.trace_id, span_id=trace.child().span_id,
                parent_id=trace.span_id, started_at=0.0,
                run_id=getattr(call_ctx, "run_id", ""), step=getattr(call_ctx, "step", None),
                attributes={"segments": out.segments, "prefix_hash": out.fingerprint,
                            "dropped": list(out.dropped)})


async def assemble(ctx: RunContext, memory: MemoryPlane, tools: ToolPlane) -> Assembled:
    cfg, rs = ctx.config, ctx.state
    session = await memory.session(rs.session_id) if cfg.sessions else None
    recalled = (await memory.recall(rs.principal, cfg.product, rs.goal, k=cfg.memory_k)
                if cfg.memory else [])
    retrieved = await prefetch_for_step(ctx, memory)      # only if the plan asks (§48.5)
    assembler = ASSEMBLERS[rs.assembler_version]          # pinned per run
    out = assembler.assemble(
        rs, window=ctx.model_window,
        sources=Sources(session=session, memories=recalled, passages=retrieved,
                        tools=ctx.tool_definitions, pinned=rs.pinned,
                        notes=ctx.notes,                  # budget warnings, staleness
                        history=ctx.messages, instructions=cfg.instructions),
        drop_tags=missing_permissions(rs.principal, ctx.capability))   # §99.4.1
    ctx.sink.emit(context_span(out, ctx.call_ctx))        # §71.1.1: segment tokens,
    return out                                            # prefix hash, dropped items
