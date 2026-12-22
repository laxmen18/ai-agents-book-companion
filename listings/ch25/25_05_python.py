"""A minimal MCP-style stdio server. Illustrative: check field names and
the protocol version against the current specification before shipping."""
import json, sys

TOOLS = [{
    "name": "search_tickets",
    "description": ("Search support tickets by text. Returns up to `limit` "
                    "tickets with id, date and subject.\n"
                    "Does NOT search knowledge-base articles."),
    "inputSchema": {
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 2},
                       "limit": {"type": "integer", "minimum": 1,
                                 "maximum": 20, "default": 5}},
        "required": ["query"],
        "additionalProperties": False,
    },
}]


def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")

    if method == "initialize":
        return ok(mid, {"protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "tickets", "version": "0.9.1"}})

    if method == "notifications/initialized":
        return None                        # notifications get no reply

    if method == "tools/list":
        return ok(mid, {"tools": TOOLS})

    if method == "tools/call":
        name = msg["params"]["name"]
        args = msg["params"].get("arguments", {})
        if name != "search_tickets":
            return err(mid, -32602, f"unknown tool {name!r}")
        try:
            text = do_search(**args)
        except Exception as exc:
            # A TOOL failure, not a protocol failure: a successful result
            # with isError set. Section 25.2.4's distinction, in one branch.
            return ok(mid, {"content": [{"type": "text",
                                         "text": f"ERROR search failed\n"
                                                 f"CAUSE {exc}"}],
                            "isError": True})
        return ok(mid, {"content": [{"type": "text", "text": text}],
                        "isError": False})

    return err(mid, -32601, f"unknown method {method!r}")


def ok(mid, result):  return {"jsonrpc": "2.0", "id": mid, "result": result}
def err(mid, code, m): return {"jsonrpc": "2.0", "id": mid,
                               "error": {"code": code, "message": m}}


def main() -> None:
    for line in sys.stdin:                 # newline-delimited JSON
        line = line.strip()
        if not line:
            continue
        reply = handle(json.loads(line))
        if reply is not None:              # notifications produce nothing
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()             # without this, the client hangs
