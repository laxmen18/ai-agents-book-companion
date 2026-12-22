def check_grounded(record, doc_text: str) -> list[Finding]:
    out = []
    for field, value in record.atomic_fields():
        if not appears_in(value, doc_text, numeric_tolerance=0.01):
            out.append(Finding(criterion_id=f"ground:{field}", verdict="fail",
                               location=field, evidence=f"{value!r} not in source",
                               required_change=f"re-extract {field}"))
    return out
