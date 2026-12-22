@dataclass
class Commitment:
    id: str
    counterparty: str                 # contact id
    what: str                         # "send the Q3 deck"
    source_msg: str                   # the sent message that created it
    due: DateRange | None
    status: Literal["open", "closed", "dropped"] = "open"
    closed_by: str | None = None      # evidence id

def try_close(c: Commitment, mailbox: Mailbox, cal: Calendar) -> Commitment:
    since = mailbox.sent_at(c.source_msg)
    for msg in mailbox.sent_to(c.counterparty, since=since):
        if matches_deliverable(msg, c.what):          # attachment name, subject, link
            return replace(c, status="closed", closed_by=msg.id)
    for ev in cal.created_with(c.counterparty, since=since):
        if matches_deliverable(ev, c.what):
            return replace(c, status="closed", closed_by=ev.id)
    return c
