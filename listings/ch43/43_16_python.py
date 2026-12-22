ASK_HUMAN = Tool(
    name="ask_human",
    description=("Ask a person a question you cannot answer with the tools you have. "
                 "The run stops until they reply, which may take hours. Use it when you "
                 "have tried different approaches and none has worked, not as a first resort."),
    schema={"type": "object", "properties": {"question": {"type": "string"}},
            "required": ["question"], "additionalProperties": False},
    handler=lambda question: tool_error(
        "ask_human is not connected in this deployment",
        because="no escalation desk was configured",
        now_what="say what you could not do and stop"),
)
ASK_HUMAN_EFFECT = Effect(Effect.READ, requires_approval=True)     # it suspends the run
