def summarize_ci(run: CiRun) -> str:
    failed = [j for j in run.jobs if j.failed]
    if not failed:
        return f"CI passed ({len(run.jobs)} jobs, {run.duration_s}s)"
    pattern = matrix_pattern(failed, run.jobs)       # "3.10 only", "all", ...
    first = failed[0]
    return (f"CI failed: {len(failed)}/{len(run.jobs)} jobs. Pattern: {pattern}\n"
            f"{first.name}: {extract_failure(first)}\n"
            f"{'Same failure in all failed jobs.' if same_failure(failed) else ''}")
