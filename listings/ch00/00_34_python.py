import sqlite3

conn = sqlite3.connect("support.db")
conn.executescript("DROP TABLE IF EXISTS invoices; DROP TABLE IF EXISTS customers;")
conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT)")
conn.execute("""CREATE TABLE invoices (
    id INTEGER PRIMARY KEY, customer_id INTEGER,
    month TEXT, amount REAL, status TEXT)""")
conn.execute("INSERT INTO customers VALUES (1, 'maya@example.com')")
conn.executemany("INSERT INTO invoices VALUES (?, ?, ?, ?, ?)", [
    (101, 1, "2026-02", 49.00, "paid"),
    (102, 1, "2026-03", 49.00, "paid"),
    (103, 1, "2026-03", 49.00, "paid"),
])
conn.commit()
rows = conn.execute("SELECT id, amount FROM invoices "
                    "WHERE month = '2026-03' ORDER BY id").fetchall()
print(rows)
conn.execute("UPDATE invoices SET status = 'refunded' WHERE id = 103")
conn.commit()
for row in conn.execute("""SELECT customers.email, invoices.id, invoices.status
        FROM invoices JOIN customers ON invoices.customer_id = customers.id
        WHERE invoices.month = '2026-03' ORDER BY invoices.id"""):
    print(row)
