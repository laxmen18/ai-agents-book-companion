SECRETISH = [re.compile(p) for p in (
    r"(?i)\b(api[_-]?key|secret|token|password)\b\s*[:=]",
    r"\b[A-Za-z0-9_\-]{32,}\b",                  # long opaque strings
)]

def outbound_check(url: str, ctx) -> Finding | None:
    parsed = urlsplit(url)
    if parsed.hostname not in ctx.egress.allowlist:
        return Finding.blocked_host(parsed.hostname)
    blob = unquote(parsed.path + "?" + parsed.query)
    if len(blob) > 512 or any(p.search(blob) for p in SECRETISH):
        return Finding.suspicious_payload(len(blob))
    if ctx.private_values and any(v in blob for v in ctx.private_values):
        return Finding.private_value_in_url()        # exact match, cheap
    return None
