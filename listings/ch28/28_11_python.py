def should_write(candidate: Candidate, stores) -> tuple[bool, str]:
    if stores.has_system_of_record(candidate.subject, candidate.kind):
        return False, "system of record exists"
    if candidate.source == "extracted" and candidate.support < 2:
        return False, "single-mention inference"      # the big one
    if candidate.kind == "state" and candidate.valid_until is None:
        return False, "state with no expiry"
    existing = stores.semantic.find_similar(candidate, threshold=0.9)
    if existing and existing.source == "user_stated" \
            and candidate.source == "extracted":
        return False, "would weaken a user-stated memory"   # section 29.3
    return True, ""
