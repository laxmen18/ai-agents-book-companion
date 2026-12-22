def egress_alerts(window: EgressLog) -> list[Alert]:
    by_run = window.denied().group_by("run_id")
    alerts = [Alert.run_denied(r, n) for r, n in by_run.items() if n >= 1]
    by_host = window.denied().group_by("host")
    alerts += [Alert.campaign(h, runs) for h, runs in by_host.items()
               if len(runs) >= 3]            # several runs, same destination
    return alerts
