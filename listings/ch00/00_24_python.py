import json

request = {
    "invoice_id": "INV-1042",
    "amount": 49.0,
    "notify_customer": True,
    "note": None,
}
text = json.dumps(request)
print(text)

received = json.loads(text)
print(type(received), received["amount"] + 1, received["note"])
