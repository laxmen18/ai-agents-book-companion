import uuid

refunds_paid = []                       # what the payment service has actually done
seen_keys = {}                          # idempotency key -> the answer we gave

def refund(invoice_id, amount, idempotency_key):
    if idempotency_key in seen_keys:    # a repeat: hand back the first answer
        return seen_keys[idempotency_key]
    refunds_paid.append((invoice_id, amount))
    receipt = f"refund-{len(refunds_paid)} for invoice {invoice_id}"
    seen_keys[idempotency_key] = receipt
    return receipt

key = str(uuid.uuid4())                 # made once, before the first attempt
print(refund(103, 49.00, key))          # the reply is lost on the way back...
print(refund(103, 49.00, key))          # ...so the caller retries with the same key
print("refunds actually paid:", len(refunds_paid))
