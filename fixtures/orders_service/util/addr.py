"""Address formatting for invoices and order views."""


def format_address(addr) -> str:
    parts = [addr.line1]
    if addr.line2:
        parts.append(addr.line2)
    parts.append(f"{addr.postcode} {addr.city}")
    parts.append(addr.country)
    return ", ".join(parts)


def format_short(addr) -> str:
    if addr is None:
        return ""
    return f"{addr.city}, {addr.country}"
