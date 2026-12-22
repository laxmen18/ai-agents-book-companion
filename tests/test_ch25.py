"""Chapter 25: the server the chapter prints, run as the chapter says to.

There is no stage for Chapter 25 in ref/. The printed listing is the code:
this test takes it from the manuscript, gives it the one function the chapter
leaves out, runs it as a subprocess and talks to it over stdio in the wire
format of the 2026-07-28 revision of the Model Context Protocol.
"""
import json
import subprocess
import sys
import unittest

from tests import _path  # noqa: F401
from tests.test_listings import find_listing

NS = "io.modelcontextprotocol/"
META = {NS + "protocolVersion": "2026-07-28",
        NS + "clientInfo": {"name": "acme-agent", "version": "2.4.0"},
        NS + "clientCapabilities": {}}

SEARCH = '''

def do_search(query, limit=5):
    if len(query) < 2:
        raise ValueError("query too short")
    return "tkt_4410  2026-03-14  Double charge on my order"


main()
'''


def request(mid, method, **params):
    return {"jsonrpc": "2.0", "id": mid, "method": method,
            "params": {**params, "_meta": META}}


def converse(*messages) -> dict:
    """Send the messages, one per line, and return the replies by id."""
    source = find_listing("25", '"""A minimal MCP stdio server') + SEARCH
    done = subprocess.run([sys.executable, "-c", source],
                          input="".join(json.dumps(m) + "\n" for m in messages),
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return {reply["id"]: reply for reply in map(json.loads, done.stdout.splitlines())}


class ThePrintedServer(unittest.TestCase):
    def test_discovery_then_a_list_then_a_call(self):
        got = converse(request(1, "server/discover"),
                       request(2, "tools/list"),
                       request(3, "tools/call", name="search_tickets",
                               arguments={"query": "double charge", "limit": 5}))
        found = got[1]["result"]
        self.assertEqual(found["supportedVersions"], ["2026-07-28"])
        self.assertIn("tools", found["capabilities"])
        listed = got[2]["result"]
        self.assertEqual([t["name"] for t in listed["tools"]], ["search_tickets"])
        called = got[3]["result"]
        self.assertFalse(called["isError"])
        self.assertIn("tkt_4410", called["content"][0]["text"])
        for reply in got.values():                   # every result says what kind it is,
            self.assertEqual(reply["result"]["resultType"], "complete")
            self.assertIn(NS + "serverInfo", reply["result"]["_meta"])      # and who sent it
        for cacheable in (found, listed):            # and these two, how long they keep
            self.assertGreater(cacheable["ttlMs"], 0)
            self.assertIn(cacheable["cacheScope"], ("public", "private"))

    def test_a_tool_that_fails_and_a_call_that_never_happened_are_different(self):
        got = converse(request(1, "tools/call", name="search_tickets", arguments={"query": "x"}),
                       request(2, "tools/call", name="search_tickets", arguments={"q": "refund"}),
                       request(3, "tools/call", name="delete_tickets", arguments={}))
        self.assertTrue(got[1]["result"]["isError"])             # the tool ran and said no
        self.assertTrue(got[2]["result"]["isError"])             # bad arguments: the model's to fix
        self.assertEqual(got[3]["error"]["code"], -32602)        # no such tool: nothing ran
        self.assertNotIn("result", got[3])

    def test_each_request_is_judged_on_its_own(self):
        bare = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        old = request(2, "tools/list")
        old["params"]["_meta"] = META | {NS + "protocolVersion": "1900-01-01"}
        got = converse(bare, old, request(3, "tools/list"))
        self.assertEqual(got[1]["error"]["code"], -32602)        # no _meta: malformed
        self.assertEqual(got[2]["error"]["code"], -32022)        # a version it does not speak
        self.assertEqual(got[2]["error"]["data"],
                         {"supported": ["2026-07-28"], "requested": "1900-01-01"})
        self.assertIn("tools", got[3]["result"])                 # and the next one is fine

    def test_a_client_from_before_the_revision_is_told_what_to_speak(self):
        hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                            "clientInfo": {"name": "old", "version": "1"}}}
        got = converse(hello)
        self.assertIn("2026-07-28", got[1]["error"]["message"])

    def test_a_notification_gets_no_answer(self):
        got = converse({"jsonrpc": "2.0", "method": "notifications/cancelled",
                        "params": {"requestId": 9}},
                       request(1, "server/discover"))
        self.assertEqual(list(got), [1])


if __name__ == "__main__":
    unittest.main()
