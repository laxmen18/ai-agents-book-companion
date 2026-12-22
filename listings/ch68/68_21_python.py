"""evalh.report: summary report and CI gate. Exit codes: 0 pass, 1 regression,
2 invalid batch (rerun), 3 harness error."""
from .scoring import run_passes
from .stats import per_task_rates, paired_bootstrap, verdict, wilson, non_inferior

def batch_outcomes(store, batch_id, config_id, primary_versions, tasks):
    runs = [r for r in store.final_runs(batch_id) if r["config_id"] == config_id]
    counted = [r for r in runs if r["status"] != "infra_error"]
    scores = store.scores_for([r["run_id"] for r in counted], primary_versions)
    out, gates_failed, missing = [], [], 0
    for r in counted:
        task = tasks[r["task_id"]]
        ss = scores[r["run_id"]]
        if not any(s.scorer == task.primary for s in ss):
            missing += 1
        ok = run_passes(ss, task.primary)
        out.append((r["task_id"], ok))
        gates_failed += [(r["run_id"], s.scorer) for s in ss
                         if s.is_gate and not s.passed]
    return {"outcomes": out, "n_runs": len(runs), "excluded": len(runs) - len(counted),
            "gates_failed": gates_failed, "missing_primary": missing}

def compare(store, batch_id, base_cfg, cand_cfg, versions, tasks,
            margin=0.02, max_exclusion=0.02, zero_gates=()):
    b = batch_outcomes(store, batch_id, base_cfg, versions, tasks)
    c = batch_outcomes(store, batch_id, cand_cfg, versions, tasks)
    lines, code = [], 0

    for name, side in (("baseline", b), ("candidate", c)):
        rate = side["excluded"] / max(side["n_runs"], 1)
        if rate > max_exclusion:
            lines.append(f"INVALID: {name} excluded {side['excluded']}"
                         f"/{side['n_runs']} runs (infra)")
            code = 2
        if side["missing_primary"]:
            lines.append(f"INVALID: {name} has {side['missing_primary']} runs "
                         f"without a primary score at the requested version")
            code = 2
    if code == 2:
        return code, "\n".join(lines)

    delta, lo, hi, n_tasks = paired_bootstrap(per_task_rates(b["outcomes"]),
                                              per_task_rates(c["outcomes"]))
    k = sum(ok for _, ok in c["outcomes"])
    wl, wh = wilson(k, len(c["outcomes"]))
    lines.append(f"task success  delta {delta:+.3f}  95% CI [{lo:+.3f}, {hi:+.3f}]"
                 f"  over {n_tasks} tasks: {verdict(delta, lo, hi)}")
    lines.append(f"candidate level {k}/{len(c['outcomes'])}  Wilson [{wl:.3f}, {wh:.3f}]")

    if not non_inferior(lo, margin):
        lines.append(f"FAIL: lower bound {lo:+.3f} below non-inferiority "
                     f"margin -{margin:.3f}")
        code = 1
    violated = [g for g in c["gates_failed"] if g[1] in zero_gates]
    if violated:
        lines.append(f"FAIL: {len(violated)} zero-tolerance gate failures, "
                     f"first: {violated[0]}")
        code = 1
    lines.append("PASS" if code == 0 else "")
    return code, "\n".join(l for l in lines if l)
