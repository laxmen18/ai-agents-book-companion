class Redactor:
    def __init__(self, patterns: list[Pattern], ner: EntityModel, keys: TenantKeys):
        self.patterns, self.ner, self.keys = patterns, ner, keys

    def redact(self, text: str, run_id: str, tenant: str) -> Redacted:
        out, notes = text, []
        for p in self.patterns:                            # precise: structured data
            n = 0
            if p.category in ("secret", "card", "gov_id"):
                out, n = p.sub(out, lambda m: f"[{p.category.upper()}]")
            elif p.category in ("email", "phone"):
                out, n = p.sub(out, lambda m: self._pseudonym(m.group(), run_id, p))
            notes.append((p.category, n))
        names = self.ner.find(out, kinds={"PERSON", "ADDRESS"})   # imprecise: prose
        encrypted = self.keys.encrypt(tenant, out) if names else None
        return Redacted(text=out if not names else None,    # names present: store
                        encrypted=encrypted, notes=notes)   # only the encrypted form

    def _pseudonym(self, value: str, run_id: str, p: Pattern) -> str:
        digest = hmac.new(self.keys.pseudonym_key(run_id), value.encode(),
                          "sha256").hexdigest()[:8]
        return f"{p.category.upper()}_{digest}"             # same value, same tag,
                                                            # within one run only
