import sqlite3

conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE accounts (name TEXT PRIMARY KEY, balance INTEGER)")
conn.executemany("INSERT INTO accounts VALUES (?, ?)", [("alice", 100), ("bob", 0)])
conn.commit()
MOVE = "UPDATE accounts SET balance = balance + ? WHERE name = ?"

def transfer(amount, crash_halfway=False):
    with conn:  # one transaction: commit at the end, roll back on any exception
        conn.execute(MOVE, (-amount, "alice"))
        if crash_halfway:
            raise RuntimeError("machine died between the two updates")
        conn.execute(MOVE, (amount, "bob"))

transfer(30)
try:
    transfer(50, crash_halfway=True)
except RuntimeError as error:
    print("failed:", error)
print(conn.execute("SELECT name, balance FROM accounts ORDER BY name").fetchall())
