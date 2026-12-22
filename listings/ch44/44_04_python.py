def invalid(self, call: ToolCall) -> str | None:
    """Section 44.3: the schema the model was shown is the validator. A
    call that breaks it is answered here and never reaches the handler,
    so a handler can rely on what its schema says."""
    if call.name not in self.registry:
        return None                         # the registry says so itself
    wrong = violations(self.registry[call.name].schema, call.arguments)
    if not wrong:
        return None
    return (f"ERROR {call.name} was not called\nCAUSE {'; '.join(wrong)}\n"
            f"NEXT  call it again with arguments that match its schema")
