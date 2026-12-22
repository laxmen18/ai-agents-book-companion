import json

with open("run.log", "w") as log:       # start fresh for the example
    pass

def record(event):
    with open("run.log", "a") as log:   # "a" means append: never overwrite
        log.write(json.dumps(event) + "\n")

record({"step": 1, "type": "tool_call", "tool": "lookup_customer"})
record({"step": 2, "type": "tool_call", "tool": "list_invoices"})
record({"step": 3, "type": "refund_issued", "invoice": 103})
# ... the process crashes here. A new process starts and replays the log:
state = {"last_step": 0, "refunded": []}
with open("run.log") as log:
    for line in log:
        event = json.loads(line)
        state["last_step"] = event["step"]
        if event["type"] == "refund_issued":
            state["refunded"].append(event["invoice"])
print(state)
