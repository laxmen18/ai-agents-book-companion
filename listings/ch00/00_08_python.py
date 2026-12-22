with open("refunds.log", "a") as log:
    log.write("INV-1042 refunded 49.00\n")
print(log.closed)
