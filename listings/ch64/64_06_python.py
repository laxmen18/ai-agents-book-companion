def redact_for_context(text: str, known_secrets: SecretSet) -> str:
    for s in known_secrets.values():          # exact values this run can see
        text = text.replace(s, "[REDACTED]")
    return SECRET_PATTERNS.sub("[REDACTED]", text)   # structural patterns
