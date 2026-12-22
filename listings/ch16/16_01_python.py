cust = customers(region="EU")
recent = orders(since=days_ago(30), customer_ids=[c.id for c in cust])
contacted = {c.customer_id for c in contacts(since=days_ago(30))}
target = [o for o in recent if o.customer_id not in contacted]

by_country = {}
for o in target:
    row = by_country.setdefault(o.country, {"n": 0, "value": 0.0})
    row["n"] += 1
    row["value"] += o.total
print(sorted(by_country.items(), key=lambda kv: -kv[1]["value"])[:10])
