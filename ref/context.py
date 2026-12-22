"""context.py: the context assembler of Chapter 30.

Printed parts, in order: ContextBudget and assert_fits (30.2), select_greedy
(30.4.2), the tool-output compressors (30.5), PrefixWatcher (30.7.2),
budget_for (30.8), the interfaces and ContextAssembler (30.9). Everything else
here is the concrete wiring for the Chapter 11 codebase agent: seven segments
over a Chapter 18 RunState, a scorer, and the message layout.

One design decision worth knowing before reading: the trajectory is rendered
as text inside a user message, not as native assistant/tool messages. That
makes eviction free of the provider rule that every tool result must follow
its call, at the cost of the model seeing its past actions as a transcript.
rs.messages keeps the native record; the assembled context is a view.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
from dataclasses import dataclass, field, replace
from typing import Callable, Literal, Protocol

from model import Message
from machine import RunState

@dataclass(frozen=True)
class ContextBudget:
    window: int
    output_reserve: int
    segments: dict[str, int]          # segment name -> max tokens

    def __post_init__(self) -> None:
        committed = sum(self.segments.values()) + self.output_reserve
        if committed > self.window:
            raise ValueError(
                f"budget oversubscribed: {committed} > {self.window}"
            )

    @property
    def assembly_ceiling(self) -> int:
        return self.window - self.output_reserve


class ContextOverflow(Exception):
    def __init__(self, *, used: int, ceiling: int, per_segment: dict[str, int]):
        super().__init__(f"context {used} tokens > ceiling {ceiling}: {per_segment}")
        self.used, self.ceiling, self.per_segment = used, ceiling, per_segment


def assert_fits(context: AssembledContext, budget: ContextBudget) -> None:
    used = context.token_count
    if used > budget.assembly_ceiling:
        raise ContextOverflow(
            used=used,
            ceiling=budget.assembly_ceiling,
            per_segment=context.segment_tokens,   # for the incident report
        )


# --- Candidates and counting (not printed) ----------------------------------
def count_tokens(text: str) -> int:
    """Four characters per token, as agent.estimate_tokens. Replace with the
    provider's tokenizer when the budget is tight enough for it to matter."""
    return (len(text) + 3) // 4


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def lerp(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


@dataclass(frozen=True)
class Candidate:
    id: str
    segment: str
    text: str
    step: int = 0                   # the step it came from, for recency
    kind: str = ""                  # tool name, or "turn", "digest", ...
    full: str | None = None         # original text, when this is compressed

    @property
    def tokens(self) -> int:
        return max(1, count_tokens(self.text))


MIN_DENSITY = 1e-4                  # fitted on the harness; see 30.4.2
RESERVE = 8_000                     # output tokens reserved for the reply


def select_greedy(pool: list[Candidate], budget: int, score) -> list[Candidate]:
    """Lazy greedy on marginal utility per token, under a token budget.
    Rescoring is deferred until a candidate is actually a contender."""
    def density(c, selected):
        return score(c, selected=selected) / c.tokens

    # (negated density, generation, position, candidate): the position breaks
    # ties, so two candidates are never compared with each other.
    heap = [(-density(c, []), 0, i, c) for i, c in enumerate(pool)]   # gen 0
    heapq.heapify(heap)
    selected, used, gen = [], 0, 0

    while heap and used < budget:
        neg_d, c_gen, i, cand = heapq.heappop(heap)
        if c_gen != gen:                      # stale: rescore and reinsert
            heapq.heappush(heap, (-density(cand, selected), gen, i, cand))
            continue
        if -neg_d < MIN_DENSITY:
            break                             # below this, stop entirely
        if cand.tokens > budget - used:
            continue                          # skip, do not stop (section 28.6)
        selected.append(cand)
        used += cand.tokens
        gen += 1                              # everything else is now stale
    return selected


REDUNDANCY_WEIGHT = {
    ("retrieved", "retrieved"):   1.0,
    ("retrieved", "trajectory"):  0.9,   # already seen it, mostly waste
    ("retrieved", "compacted"):   0.4,   # the summary is lossy; a re-read
                                         # of the original is often worth it
    ("task_restatement", "task"): 0.0,   # deliberate; section 30.3.4
}


# --- 30.5: compressing tool output ------------------------------------------
_STASH: dict[str, str] = {}


def stash(text: str) -> str:
    key = sha12(text)
    _STASH[key] = text
    return key


def expand(key: str) -> str:
    """A tool the agent can call to get the full output back (30.5.3)."""
    return _STASH.get(key, f"ERROR: nothing stashed under {key!r}")


def _lines_within(lines: list[str], budget: int) -> list[str]:
    out, used = [], 0
    for line in lines:
        t = count_tokens(line) + 1
        if used + t > budget:
            break
        out.append(line)
        used += t
    return out


def keep_failures_and_summary(text: str, budget: int) -> str:
    lines = text.splitlines()
    keep = [l for l in lines if "FAIL" in l or "Error" in l or "passed" in l or "failed" in l]
    return "\n".join(_lines_within(keep or lines[-5:], budget))


def top_n_matches_with_context(text: str, budget: int) -> str:
    lines = text.splitlines()
    kept = _lines_within(lines, budget)
    return "\n".join(kept) + f"\n[showing {len(kept)} of {len(lines)} matching lines]"


def signatures_plus_target_body(text: str, budget: int) -> str:
    lines = text.splitlines()
    sigs = [l for l in lines if l.split(": ", 1)[-1].lstrip().startswith(("def ", "class "))]
    return "\n".join(_lines_within(sigs, budget)) or "\n".join(_lines_within(lines, budget))


def elide_by_extension(text: str, budget: int) -> str:
    names = text.splitlines()
    by_ext: dict[str, int] = {}
    for n in names:
        by_ext[n.rsplit(".", 1)[-1] if "." in n else "dir"] = by_ext.get(
            n.rsplit(".", 1)[-1] if "." in n else "dir", 0) + 1
    head = _lines_within(names, budget // 2)
    return "\n".join(head) + "\n[" + ", ".join(f"{v} {k}" for k, v in sorted(by_ext.items())) + "]"


def top_passages_only(text: str, budget: int) -> str:
    passages = text.split("\n\n")
    return "\n\n".join(_lines_within(passages, budget))


def summarise_page(text: str, budget: int) -> str:
    """Abstractive in the book: a model call. Extractive here, so the
    repository runs offline; swap in a model call behind the same signature."""
    return "\n".join(_lines_within(text.splitlines(), budget))


def _truncate(text: str, budget: int) -> str:
    return "\n".join(_lines_within(text.splitlines(), budget))


@dataclass(frozen=True)
class ToolCompressor:
    kind: str                       # structural | extractive | abstractive
    fn: Callable[[str, int], str]
    recoverable: bool               # section 30.5.3

DEFAULT = ToolCompressor("structural", _truncate, True)

COMPRESSORS: dict[str, ToolCompressor] = {
    "run_tests":  ToolCompressor("extractive", keep_failures_and_summary, True),
    "grep":       ToolCompressor("structural", top_n_matches_with_context, True),
    "read_file":  ToolCompressor("structural", signatures_plus_target_body, True),
    "list_dir":   ToolCompressor("structural", elide_by_extension, True),
    "search_kb":  ToolCompressor("extractive", top_passages_only, True),
    "fetch_url":  ToolCompressor("abstractive", summarise_page, True),
}
COMPRESSORS["search"] = COMPRESSORS["grep"]     # not printed: the fixture's name for it

def compress(tool_name: str, output: str, budget: int) -> str:
    c = COMPRESSORS.get(tool_name, DEFAULT)
    if count_tokens(output) <= budget:
        return output
    out = c.fn(output, budget)
    if c.recoverable:
        out += f"\n[compressed from {count_tokens(output)} tokens; " \
               f"full output: expand(\"{stash(output)}\")]"
    return out


INCUMBENT_BONUS = 0.05      # fitted; large enough to damp, small enough to yield


class PrefixWatcher:
    """Hash the cacheable prefix each step. When it changes, say where."""
    def __init__(self):
        self.prev: str | None = None
        self.prev_hash: str | None = None

    def check(self, prefix: str, step: int) -> str | None:
        h = hashlib.sha256(prefix.encode()).hexdigest()[:12]
        if self.prev_hash is not None and h != self.prev_hash:
            # The first differing line is almost always the whole story.
            a, b = self.prev.splitlines(), prefix.splitlines()
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y),
                     min(len(a), len(b)))
            msg = (f"step {step}: prefix changed at line {i}\n"
                   f"  was: {a[i][:120] if i < len(a) else '<end>'!r}\n"
                   f"  now: {b[i][:120] if i < len(b) else '<end>'!r}")
            self.prev, self.prev_hash = prefix, h
            return msg
        self.prev, self.prev_hash = prefix, h
        return None


def budget_for(step: int, window: int, reserve: int) -> ContextBudget:
    """Segment budgets as a function of progress. Fitted, not guessed:
    see section 30.10 for the procedure."""
    p = min(1.0, step / 40.0)                     # 0 at start, 1 by step 40
    return ContextBudget(
        window=window, output_reserve=reserve,
        segments={
            "identity":   2_500,                                  # fixed
            "tools":      6_000,                                  # fixed
            "task":         800,                                  # fixed
            "retrieved":  int(lerp(24_000,  8_000, p)),
            "trajectory": int(lerp( 2_000, 60_000, p)),
            "progress":   int(lerp(   400,  3_000, p)),
            "compacted":  int(lerp(     0, 12_000, p)),
            "restate":      250,                                  # section 30.3.4
        })


class Segment(Protocol):
    name: str
    stability: Literal["static", "session", "append", "rewritten"]
    def candidates(self, state: RunState) -> list[Candidate]: ...
    def render(self, chosen: list[Candidate]) -> str: ...

class Scorer(Protocol):
    def __call__(self, c: Candidate, *, selected: list[Candidate],
                 state: RunState) -> float: ...

class Compressor(Protocol):
    def __call__(self, c: Candidate, budget_tokens: int) -> Candidate: ...

@dataclass
class AssembledContext:
    messages: list[Message]
    segment_tokens: dict[str, int]      # for section 30.9.3 and the incident report
    prefix_hash: str                    # for section 30.7.2's watcher
    dropped: list[tuple[str, str]]      # (item id, reason) -- keep this

    @property
    def token_count(self) -> int:
        return sum(self.segment_tokens.values())


class ContextAssembler:
    def __init__(self, segments: list[Segment], scorer: Scorer,
                 compressors: dict[str, Compressor], budget_fn):
        self.segments = segments
        self.scorer, self.compressors = scorer, compressors
        self.budget_fn = budget_fn

    def assemble(self, state: RunState, window: int) -> AssembledContext:
        budget = self.budget_fn(state.step, window, RESERVE)
        rendered: dict[str, str] = {}
        tokens: dict[str, int] = {}
        dropped: list[tuple[str, str]] = []

        for seg in self.segments:
            cap = budget.segments[seg.name]
            pool = seg.candidates(state)

            # 1. Compress before selecting: compression changes density,
            #    and selecting first would pick the wrong items.
            comp = self.compressors.get(seg.name)
            if comp:
                pool = [comp(c, cap // 4) if c.tokens > cap // 4 else c
                        for c in pool]

            # 2. Select under this segment's cap.
            if seg.stability in ("static", "session"):
                chosen = pool                       # never selected over
            else:
                chosen = select_greedy(
                    pool, cap,
                    lambda c, selected: self.scorer(c, selected=selected,
                                                    state=state))
                chosen_ids = {c.id for c in chosen}
                dropped += [(c.id, "below budget or density")
                            for c in pool if c.id not in chosen_ids]

            rendered[seg.name] = seg.render(chosen)
            tokens[seg.name] = count_tokens(rendered[seg.name])

        assembled = AssembledContext(
            messages=self._to_messages(rendered), segment_tokens=tokens,
            prefix_hash=sha12("".join(rendered[s.name] for s in self.segments
                                      if s.stability in ("static", "session"))),
            dropped=dropped)
        assert_fits(assembled, budget)              # section 30.2.3
        return assembled

    # -- not printed: the layout ------------------------------------------
    LAYOUT = ("identity", "task", "progress", "compacted", "retrieved",
              "trajectory", "restate")

    def _to_messages(self, rendered: dict[str, str]) -> list[Message]:
        """Static first (the cacheable prefix, 30.7), then everything that
        changes, then the restated task last (30.3.4)."""
        system = rendered.get("identity", "")
        body = [f"## {name}\n{rendered[name]}" for name in self.LAYOUT[1:]
                if rendered.get(name)]
        return [Message(role="system", content=system),
                Message(role="user", content="\n\n".join(body))]


# ---------------------------------------------------------------------------
# Not printed: segments, scorer and compressor for the Chapter 11 agent.
# Each segment reads the native record, rs.messages, and never writes it.
# ---------------------------------------------------------------------------
def _turns(rs: RunState) -> list[tuple[int, Message, list[Message]]]:
    """(step, assistant message, its tool results) for every completed turn."""
    turns, step = [], 0
    msgs = rs.messages[2:]
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.role == "assistant":
            step += 1
            results = []
            j = i + 1
            while j < len(msgs) and msgs[j].role == "tool":
                results.append(msgs[j])
                j += 1
            turns.append((step, m, results))
            i = j
        else:
            i += 1
    return turns


def _turn_text(step: int, a: Message, results: list[Message], per_result: int | None) -> str:
    lines = [f"[step {step}]"]
    if a.content:
        lines.append(f"said: {a.content}")
    by_id = {r.tool_call_id: r.content or "" for r in results}
    for c in a.tool_calls:
        out = by_id.get(c.id, "(no result)")
        if per_result is not None:
            out = compress(c.name, out, per_result)
        lines.append(f"called {c.name}({json.dumps(c.arguments)})\n-> {out}")
    return "\n".join(lines)


@dataclass
class TextSegment:
    """A segment whose single candidate is a fixed piece of the run."""
    name: str
    stability: Literal["static", "session", "append", "rewritten"]
    text: Callable[[RunState], str]

    def candidates(self, state: RunState) -> list[Candidate]:
        t = self.text(state)
        return [Candidate(id=self.name, segment=self.name, text=t)] if t else []

    def render(self, chosen: list[Candidate]) -> str:
        return "\n".join(c.text for c in chosen)


@dataclass
class TrajectorySegment:
    """Verbatim recent turns. Remembers what it chose, so the compacted
    segment can summarise exactly what was evicted."""
    name: str = "trajectory"
    stability: Literal["static", "session", "append", "rewritten"] = "append"
    per_result: int = 1_500
    last_chosen: set[str] = field(default_factory=set)

    def candidates(self, state: RunState) -> list[Candidate]:
        return [Candidate(id=f"turn-{s}", segment=self.name, step=s, kind="turn",
                          text=_turn_text(s, a, r, self.per_result))
                for s, a, r in _turns(state)]

    def render(self, chosen: list[Candidate]) -> str:
        self.last_chosen = {c.id for c in chosen}
        return "\n\n".join(c.text for c in sorted(chosen, key=lambda c: c.step))


@dataclass
class CompactedSegment:
    """One line per evicted turn: what was called and how it came out.
    Extractive and mechanical; section 30.6 discusses abstractive versions."""
    trajectory: TrajectorySegment
    name: str = "compacted"
    stability: Literal["static", "session", "append", "rewritten"] = "rewritten"

    def candidates(self, state: RunState) -> list[Candidate]:
        out = []
        for s, a, results in _turns(state):
            if f"turn-{s}" in self.trajectory.last_chosen:
                continue
            by_id = {r.tool_call_id: (r.content or "") for r in results}
            parts = []
            for c in a.tool_calls:
                first = by_id.get(c.id, "").strip().splitlines()[:1]
                parts.append(f"{c.name}({json.dumps(c.arguments)}) -> "
                             f"{first[0][:100] if first else '(empty)'}")
            out.append(Candidate(id=f"digest-{s}", segment=self.name, step=s,
                                 kind="digest", text=f"step {s}: " + "; ".join(parts)))
        return out

    def render(self, chosen: list[Candidate]) -> str:
        if not chosen:
            return ""
        return ("Earlier steps, summarised (full outputs were removed from context):\n"
                + "\n".join(c.text for c in sorted(chosen, key=lambda c: c.step)))


def progress_text(rs: RunState) -> str:
    """Mechanical progress state (30.3): what was tried, what failed."""
    done, failed = [], []
    for s, a, results in _turns(rs):
        by_id = {r.tool_call_id: (r.content or "") for r in results}
        for c in a.tool_calls:
            out = by_id.get(c.id, "")
            line = f"{c.name}({json.dumps(c.arguments)})"
            (failed if out.startswith(("ERROR", "REPEAT")) else done).append(line)
    parts = [f"Steps taken: {rs.step}."]
    if done:
        parts.append("Done: " + "; ".join(done[-12:]))
    if failed:
        parts.append("Failed or repeated, do not retry unchanged: " + "; ".join(failed[-6:]))
    # What the runtime or a person has told the run since it began (39.4,
    # 43.8). It is state the model must act on, so it lives with the state.
    told = [m.content for m in rs.messages[2:] if m.role == "user" and m.content]
    if told:
        parts.append("Told since the task began:\n" + "\n".join(f"- {t}" for t in told[-5:]))
    return "\n".join(parts)


def recency_scorer(c: Candidate, *, selected: list[Candidate], state: RunState) -> float:
    """Newer is worth more; a candidate that repeats a selected one is worth
    less (REDUNDANCY_WEIGHT, Jaccard over words)."""
    if c.kind not in ("turn", "digest"):
        return 1.0                      # progress, restatement: always wanted
    age = max(0, state.step - c.step)
    u = math.exp(-age / 8.0)
    words = set(c.text.split())
    for s in selected:
        w = REDUNDANCY_WEIGHT.get((c.segment, s.segment), 0.5)
        other = set(s.text.split())
        if words and other:
            u -= w * u * len(words & other) / len(words | other)
    return max(u, 0.0)


def candidate_compressor(c: Candidate, budget_tokens: int) -> Candidate:
    """The Compressor protocol: shrink one candidate to a token budget."""
    return replace(c, text=_truncate(c.text, budget_tokens), full=c.full or c.text)


def make_assembler(budget_fn=budget_for) -> ContextAssembler:
    traj = TrajectorySegment()
    first_user = lambda rs: next((m.content for m in rs.messages if m.role == "user"), "")
    segments = [
        TextSegment("identity", "static",
                    lambda rs: rs.messages[0].content if rs.messages else ""),
        TextSegment("task", "session", first_user),
        TextSegment("progress", "rewritten", progress_text),
        TextSegment("retrieved", "rewritten", lambda rs: ""),   # no retrieval tool here
        traj,                                                    # before compacted: it
        CompactedSegment(traj),                                  # reads traj's choice
        TextSegment("restate", "rewritten",
                    lambda rs: f"Reminder, the task is: {first_user(rs)}" if rs.step >= 6 else ""),
    ]
    return ContextAssembler(segments, recency_scorer,
                            {"trajectory": candidate_compressor}, budget_fn)
