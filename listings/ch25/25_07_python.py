"""A minimal MCP stdio server for protocol revision 2026-07-28, without an
SDK. Checked against the specification in October 2026; check it again."""
import json, sys

VERSIONS = ["2026-07-28"]
NS = "io.modelcontextprotocol/"
ME = {NS + "serverInfo": {"name": "tickets", "version": "0.9.1"}}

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
    params = msg.get("params") or {}
    if mid is None:
        return None                        # a notification: never answered

    if method == "initialize":             # a client from before 2026-07-28
        return err(mid, -32601, f"no handshake: this server speaks {VERSIONS}")

    # No connection state. Each request says which protocol it is speaking
    # and what its sender can do, and is judged on that alone.
    meta = params.get("_meta") or {}
    if NS + "protocolVersion" not in meta or NS + "clientCapabilities" not in meta:
        return err(mid, -32602, "_meta must carry protocolVersion and "
                                "clientCapabilities on every request")
    if meta[NS + "protocolVersion"] not in VERSIONS:
        return err(mid, -32022, "Unsupported protocol version",
                   {"supported": VERSIONS,
                    "requested": meta[NS + "protocolVersion"]})

    if method == "server/discover":        # mandatory for a server
        return ok(mid, {"supportedVersions": VERSIONS,
                        "capabilities": {"tools": {}},
                        "ttlMs": 3_600_000, "cacheScope": "public"})

    if method == "tools/list":             # how long it may be cached, and by whom
        return ok(mid, {"tools": TOOLS, "ttlMs": 300_000, "cacheScope": "public"})

    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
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


def ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid,
            "result": {"resultType": "complete", **result, "_meta": ME}}


def err(mid, code, message, data=None):
    error = {"code": code, "message": message} | ({"data": data} if data else {})
    return {"jsonrpc": "2.0", "id": mid, "error": error}


def main() -> None:
    for line in sys.stdin:                 # newline-delimited JSON
        line = line.strip()
        if not line:
            continue
        reply = handle(json.loads(line))
        if reply is not None:              # notifications produce nothing
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()             # without this, the client hangs
