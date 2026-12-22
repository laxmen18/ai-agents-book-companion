def handle_ticket(ticket):
    intent = model.classify(ticket.body, labels=INTENTS)   # model decides *what*
    handler = HANDLERS[intent]                              # code decides *how*
    return handler(ticket)
