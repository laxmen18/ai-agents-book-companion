def consume(stream) -> Iterator[Finding]:
    """Yields each record as soon as its line completes."""
    buf = ""
    for chunk in stream:
        buf += chunk
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                yield Finding(**json.loads(line))
            except (json.JSONDecodeError, ValidationError) as exc:
                # One malformed record does not poison the stream. Log it
                # and keep going; a strict parser here loses 200 good
                # records to one bad one.
                LOG.warning("dropped malformed record: %s", exc)
