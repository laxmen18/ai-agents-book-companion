def verify(result: QueryResult, intent: QueryIntent, ref: References) -> Verification:
    issues = []
    expected_rows = intent.expected_rows()
    if expected_rows and not (0.5 * expected_rows <= result.rows <= 1.5 * expected_rows):
        issues.append(f"row count {result.rows}, expected about {expected_rows}")
    for col in intent.key_columns:
        if result.null_fraction(col) > 0.01:
            issues.append(f"{col} is null in {result.null_fraction(col):.0%} of rows")
    if (known := ref.certified_value(intent)) is not None:
        drift = abs(result.total(intent.measure) - known) / abs(known)
        if drift > 0.02:
            issues.append(f"total differs from certified figure by {drift:.1%}")
    if not result.covers(intent.time_range):
        issues.append(f"data covers {result.time_span()}, asked for {intent.time_range}")
    return Verification(ok=not issues, issues=issues)
