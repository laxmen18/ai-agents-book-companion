import queue
import threading
import time

tickets = queue.Queue()

def worker(name):
    while True:
        ticket = tickets.get()          # waits here until there is work
        if ticket is None:              # a None means "no more work, go home"
            break
        time.sleep(0.1)                 # pretend to handle the ticket
        print(f"{name} handled ticket {ticket}")

workers = [threading.Thread(target=worker, args=(f"worker-{n}",)) for n in (1, 2)]
for thread in workers:
    thread.start()
for ticket_id in range(1, 7):           # the producer: six tickets arrive
    tickets.put(ticket_id)
for _ in workers:
    tickets.put(None)
for thread in workers:
    thread.join()
print("all tickets handled")
