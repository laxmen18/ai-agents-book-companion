import contextlib
import threading
import time

balance = 100
lock = threading.Lock()

def deposit(amount, guard):
    global balance
    with guard:                         # the lock, or a stand-in that does nothing
        current = balance               # 1. read
        time.sleep(0.01)                # 2. pause: the other thread gets to run
        balance = current + amount      # 3. write

for guard in (contextlib.nullcontext(), lock):
    balance = 100
    threads = [threading.Thread(target=deposit, args=(amount, guard))
               for amount in (50, 30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    label = "with lock" if guard is lock else "no lock  "
    print(f"{label}: balance is {balance}, should be 180")
