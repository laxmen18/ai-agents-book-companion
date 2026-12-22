from typing import Annotated, TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import interrupt, Command

class State(TypedDict):
    messages: Annotated[list, add_messages]     # reducer: append, dedupe by id
    ticket_id: str
    proposed_refund: dict | None

def model_node(state: State) -> dict:
    response = llm_with_tools.invoke(state["messages"])
    return {"messages": [response]}

def route(state: State) -> str:
    last = state["messages"][-1]
    if not last.tool_calls:
        return END
    if any(c["name"] == "issue_refund" for c in last.tool_calls):
        return "approval"
    return "tools"

def approval_node(state: State) -> Command:
    call = next(c for c in state["messages"][-1].tool_calls
                if c["name"] == "issue_refund")
    decision = interrupt({"action": "issue_refund", "args": call["args"]})
    if decision == "approve":
        return Command(goto="tools")
    return Command(goto="model",
                   update={"messages": [denial_message(call, decision)]})

graph = StateGraph(State)
graph.add_node("model", model_node)
graph.add_node("tools", tool_node)              # executes the pending tool calls
graph.add_node("approval", approval_node)
graph.add_edge(START, "model")
graph.add_conditional_edges("model", route, ["tools", "approval", END])
graph.add_edge("tools", "model")

with PostgresSaver.from_conn_string(DB_URL) as checkpointer:   # a context manager
    checkpointer.setup()                        # creates its tables; run it once
    app = graph.compile(checkpointer=checkpointer)

    config = {"configurable": {"thread_id": "ticket-88213"}}
    out = app.invoke({"messages": [user_msg], "ticket_id": "t_88213"}, config)
    # The run has paused at interrupt(), and invoke has RETURNED:
    # out["__interrupt__"][0].value == {"action": "issue_refund", "args": {...}}
    # Later, in this process or another, after a person decides:
    app.invoke(Command(resume="approve"), config)
