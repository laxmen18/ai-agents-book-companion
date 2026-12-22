def route(ticket: Ticket, account: AccountSignals, clf: TicketClassifier) -> Path:
    # Hard rules first: policy decides these, not a model.
    if account.fraud_flag or account.legal_hold or account.segment == "enterprise":
        return Path.HUMAN
    p = clf.predict_proba(features(ticket, account))     # structured / judgement / human
    if p["human"] >= 0.15:                                # low threshold: recall matters
        return Path.HUMAN
    if p["structured"] >= 0.80 and workflow_for(ticket) is not None:
        return Path.TREE
    return Path.AGENT
