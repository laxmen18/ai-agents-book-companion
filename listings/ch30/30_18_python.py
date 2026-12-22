CONFIGS = {
    "baseline":      dict(strategy="concat_all"),
    "budgeted":      dict(strategy="budget", schedule="static"),
    "budgeted+sel":  dict(strategy="budget", schedule="static", select=True),
    "full":          dict(strategy="budget", schedule="dynamic", select=True,
                          compress=True, restate=True),
}

def ab(tasks, configs, n: int = 20) -> str:
    reports = {name: report(evaluate(factory_for(cfg), tasks, n=n),
                            PRICE_IN, PRICE_OUT, label=name)
               for name, cfg in configs.items()}
    base = reports["baseline"]
    return "\n".join(compare(base, r) for name, r in reports.items()
                     if name != "baseline")
