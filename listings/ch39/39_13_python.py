MIGRATIONS: dict[int, Callable[[dict], dict]] = {}

def migration(from_version: int):
    def register(fn):
        MIGRATIONS[from_version] = fn
        return fn
    return register


@migration(3)
def _v3_to_v4(raw: dict) -> dict:
    """v4 renamed `state` to `machine` and folded `tokens_in` into `budget_spent`."""
    raw["machine"] = raw.pop("state")
    raw["budget_spent"] = {"input_tokens": raw.pop("tokens_in", 0), "output_tokens": 0}
    raw["schema_version"] = 4
    return raw


def migrate(raw: dict) -> RunState:
    v = raw.get("schema_version", 1)
    while v < CURRENT_SCHEMA_VERSION:
        if v not in MIGRATIONS:
            raise UnmigratableRun(from_version=v)     # loud, not silent
        raw = MIGRATIONS[v](raw)
        v = raw["schema_version"]
    return RunState(**raw)
