def resolve_and_check(url: str, policy: EgressPolicy) -> Resolved:
    host = urlsplit(url).hostname
    if host not in policy.allow_hosts:
        raise EgressDenied(f"{host} not allowlisted")
    addrs = resolve_all(host)                     # every A and AAAA record
    for a in addrs:
        if any(ip_address(a) in net for net in policy.deny_nets):
            raise EgressDenied(f"{host} resolves to a blocked address")
    return Resolved(host, pinned_addr=addrs[0])   # connect to THIS address
