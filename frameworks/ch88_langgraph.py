#!/usr/bin/env python3
"""Chapter 88: the refund graph of section 88.2, run on LangGraph itself.

    pip install -r frameworks/requirements.txt
    python3 frameworks/ch88_langgraph.py

Nothing here is the book's runtime. It is section 88.2's graph with a scripted
model where the chapter has `llm_with_tools`, an in-memory checkpointer where
it has Postgres, and counters where a product would have effects. Section
88.5's table and section 88.5.1's trace are what this file prints.
"""
import operator
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError, InvalidUpdateError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt


class Far:
    """What a product would have on the far side: refunds made, comments posted."""
    def __init__(self):
        self.refunds, self.comments, self.approval_runs = [], 0, 0
        self.keys: set[str] = set()            # idempotency keys already honoured (24.3)


class State(TypedDict):
    messages: Annotated[list, add_messages]     # reducer: append, dedupe by id
    ticket_id: str
    proposed_refund: dict | None


def scripted_model(messages) -> AIMessage:
    """A model that is a function of what it is shown (section 44.4)."""
    if any(isinstance(m, ToolMessage) for m in messages):
        return AIMessage(content="Your refund of $49.00 has been issued.")
    if any(isinstance(m, HumanMessage) and "denied" in m.content for m in messages):
        return AIMessage(content="I could not issue that refund.")
    return AIMessage(content="", tool_calls=[{"name": "issue_refund", "id": "call_1",
                                              "args": {"order": "o_17", "amount": 49.0}}])


def build(far: Far, *, comment_first: bool = False, keyed: bool = False) -> StateGraph:
    def model_node(state: State) -> dict:
        return {"messages": [scripted_model(state["messages"])]}

    def route(state: State) -> str:
        last = state["messages"][-1]
        if not last.tool_calls:
            return END
        if any(c["name"] == "issue_refund" for c in last.tool_calls):
            return "approval"
        return "tools"

    def approval_node(state: State) -> Command:
        far.approval_runs += 1
        if comment_first:
            far.comments += 1                  # an effect BEFORE the interrupt: 88.2.1
        call = next(c for c in state["messages"][-1].tool_calls
                    if c["name"] == "issue_refund")
        decision = interrupt({"action": "issue_refund", "args": call["args"]})
        if decision == "approve":
            return Command(goto="tools")
        return Command(goto="model", update={"messages": [
            HumanMessage(content=f"refund denied: {decision}")]})

    def tool_node(state: State) -> dict:
        out = []
        for call in state["messages"][-1].tool_calls:
            key = f"{state['ticket_id']}:{call['id']}"         # this run, this call
            if keyed and key in far.keys:
                out.append(ToolMessage(content="refund ok (already made)",
                                       tool_call_id=call["id"]))
                continue
            far.keys.add(key)
            far.refunds.append(call["args"])
            out.append(ToolMessage(content="refund ok", tool_call_id=call["id"]))
        return {"messages": out}

    graph = StateGraph(State)
    graph.add_node("model", model_node)
    graph.add_node("tools", tool_node)
    graph.add_node("approval", approval_node)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", route, ["tools", "approval", END])
    graph.add_edge("tools", "model")
    return graph


START_STATE = {"messages": [HumanMessage(content="refund my damaged grinder")],
               "ticket_id": "t_88213"}


def to_the_interrupt(far: Far, thread: str = "ticket-88213", **kw):
    saver = InMemorySaver()
    app = build(far, **kw).compile(checkpointer=saver)
    config = {"configurable": {"thread_id": thread}}
    out = app.invoke(START_STATE, config)
    return app, saver, config, out


def trace() -> list[dict]:
    """Section 88.5.1: every checkpoint of one approved run, oldest first."""
    far = Far()
    app, saver, config, _ = to_the_interrupt(far)
    app.invoke(Command(resume="approve"), config)
    rows = []
    for t in reversed(list(saver.list(config))):
        state = app.get_state(t.config)
        rows.append({"step": t.metadata["step"], "source": t.metadata["source"],
                     "next": state.next, "messages": len(state.values.get("messages", [])),
                     "pending": [channel for _, channel, _ in t.pending_writes]})
    return rows


def answers() -> dict:
    """Section 88.5: the questions that can be answered by running something."""
    found = {}

    # 2. two nodes in one super-step write one key
    class One(TypedDict):
        x: int

    class Summed(TypedDict):
        x: Annotated[int, operator.add]

    def two_writers(schema):
        g = StateGraph(schema)
        g.add_node("a", lambda s: {"x": 1})
        g.add_node("b", lambda s: {"x": 2})
        for n in ("a", "b"):
            g.add_edge(START, n)
            g.add_edge(n, END)
        return g.compile()
    try:
        two_writers(One).invoke({"x": 0})
        found["two writers, no reducer"] = "accepted"
    except InvalidUpdateError as exc:
        found["two writers, no reducer"] = "InvalidUpdateError: " + str(exc).splitlines()[0]
    found["two writers, a reducer"] = two_writers(Summed).invoke({"x": 0})["x"]

    # 3. the step limit
    class Count(TypedDict):
        n: int
    g = StateGraph(Count)
    g.add_node("spin", lambda s: {"n": s["n"] + 1})
    g.add_edge(START, "spin")
    g.add_edge("spin", "spin")
    try:
        g.compile().invoke({"n": 0})
    except GraphRecursionError as exc:
        found["default step limit"] = int(str(exc).split()[3])

    # 5. one node of a super-step fails and the other does not
    runs = {"ok": 0, "flaky": 0}

    class Seen(TypedDict):
        seen: Annotated[list, operator.add]

    def ok(s):
        runs["ok"] += 1
        return {"seen": ["ok"]}

    def flaky(s):
        runs["flaky"] += 1
        if runs["flaky"] == 1:
            raise RuntimeError("first attempt fails")
        return {"seen": ["flaky"]}
    g = StateGraph(Seen)
    for name, fn in (("ok", ok), ("flaky", flaky)):
        g.add_node(name, fn)
        g.add_edge(START, name)
        g.add_edge(name, END)
    saver = InMemorySaver()
    app = g.compile(checkpointer=saver)
    cfg = {"configurable": {"thread_id": "partial"}}
    try:
        app.invoke({"seen": []}, cfg)
    except RuntimeError:
        pass
    found["kept from the failed step"] = sorted(c for _, c, _ in saver.get_tuple(cfg).pending_writes)
    app.invoke(None, cfg)
    found["runs after the retry"] = dict(runs)

    # 7 to 9. the interrupt
    far = Far()
    app, saver, config, out = to_the_interrupt(far)
    found["an interrupt writes a checkpoint"] = len(list(saver.list(config))) != 3
    found["where the interrupt is kept"] = [c for _, c, _ in saver.get_tuple(config).pending_writes]
    app.invoke(Command(resume="approve"), config)
    found["approval node ran"] = far.approval_runs

    before = []

    class Asked(TypedDict):
        answers: list

    def ask_twice(s):
        before.append(1)
        return {"answers": [interrupt("first"), interrupt("second")]}
    g = StateGraph(Asked)
    g.add_node("ask", ask_twice)
    g.add_edge(START, "ask")
    g.add_edge("ask", END)
    app = g.compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "twice"}}
    app.invoke({"answers": []}, cfg)
    app.invoke(Command(resume="A1"), cfg)
    found["two interrupts, answers"] = app.invoke(Command(resume="A2"), cfg)["answers"]
    found["two interrupts, node ran"] = len(before)
    return found


def forks() -> dict:
    """Section 88.5.2: going back to the checkpoint an approval was given at."""
    def finished(**kw):
        far = Far()
        app, saver, config, _ = to_the_interrupt(far, **kw)
        app.invoke(Command(resume="approve"), config)
        at = next(s for s in app.get_state_history(config) if s.next == ("approval",))
        return far, app, at

    found = {}
    far, app, at = finished()
    out = app.invoke(None, at.config)                       # replay from it
    found["replay"] = {"asks again": "__interrupt__" in out, "refunds": len(far.refunds)}

    far, app, at = finished()
    out = app.invoke(Command(resume="deny"), at.config)     # answer it differently
    found["a different answer, same checkpoint"] = {
        "refunds": len(far.refunds), "says": out["messages"][-1].content}

    far, app, at = finished(keyed=True)                     # the same, over a keyed tool
    app.invoke(Command(resume="deny"), at.config)
    found["a different answer, same checkpoint, keyed tool"] = {"refunds": len(far.refunds)}

    far, app, at = finished()
    fork = app.update_state(at.config, {"ticket_id": at.values["ticket_id"]})
    app.invoke(None, fork)                                  # a new branch, asked afresh
    out = app.invoke(Command(resume="deny"), fork)
    found["a different answer, on a fork"] = {
        "refunds": len(far.refunds), "says": out["messages"][-1].content}
    return found


def main() -> None:
    import importlib.metadata as md
    print(" ".join(f"{p} {md.version(p)}" for p in ("langgraph", "langgraph-checkpoint",
                                                     "langchain-core")))
    print("\none approved run, checkpoint by checkpoint")
    for i, row in enumerate(trace()):
        print(f"  c{i}  step {row['step']:>2}  {row['source']:<5}  next {str(row['next']):<14} "
              f"messages {row['messages']}  written from here: {', '.join(row['pending']) or '-'}")
    print("\nsection 88.5's questions")
    for what, value in answers().items():
        print(f"  {what:<34} {value}")
    print("\nsection 88.5.2")
    for what, value in forks().items():
        print(f"  {what:<50} {value}")


if __name__ == "__main__":
    main()
