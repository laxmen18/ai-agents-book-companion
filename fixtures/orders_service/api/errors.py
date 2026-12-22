"""HTTP error mapping."""


class NotFound(Exception):
    status = 404


def to_response(exc: Exception) -> tuple[int, dict]:
    if isinstance(exc, NotFound):
        return 404, {"error": str(exc)}
    # Anything unexpected is a 500. The stack trace goes to the log, which
    # the agent in Chapter 11 is not given; see section 11.4.2.
    return 500, {"error": "internal error"}
