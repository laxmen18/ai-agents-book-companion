def tool_error(what: str, *, because: str, now_what: str) -> str:
    """The error format used for the rest of this book.

    what      the operation that failed, in the model's vocabulary
    because   the specific cause, naming the offending value
    now_what  a concrete next action, not advice
    """
    return f"ERROR {what}\nCAUSE {because}\nNEXT  {now_what}"
