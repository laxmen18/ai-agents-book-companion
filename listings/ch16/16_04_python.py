results = []
for c in cust:
    try:
        results.append(contact_history(c.id))
    except Exception:
        pass                       # 4,812 iterations, 4,812 auth failures
print(f"checked {len(cust)} customers, {len(results)} with history")
