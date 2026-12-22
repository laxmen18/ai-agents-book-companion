prompt = 'Extract the invoice ID and amount. Reply with JSON only: {"id": ..., "amount": ...}'
raw = call_the_model(prompt)
data = json.loads(raw)       # and here is where it goes wrong
