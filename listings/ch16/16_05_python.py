"""kernel.py: a persistent execution session. The subprocess and container
plumbing is in the companion repository; this is the logic.
"""
import io, contextlib, time, traceback
from dataclasses import dataclass


@dataclass
class Execution:
    stdout: str
    error: str | None
    new_bindings: dict[str, str]      # name -> describe() output
    elapsed_ms: float


class Kernel:
    def __init__(self, library: dict, namespace_budget: int = 2_000_000_000):
        self.ns: dict = dict(library)          # section 16.5's functions
        self.protected = set(library)          # the model may not rebind these
        self.budget = namespace_budget

    def run(self, source: str, timeout_s: float = 30.0) -> Execution:
        problems = lint(source)                # section 16.6's bare-except check
        if problems:
            return Execution("", f"REJECTED: {problems[0]}", {}, 0.0)

        before = set(self.ns)
        buf = io.StringIO()
        t0 = time.perf_counter()
        try:
            with contextlib.redirect_stdout(buf), deadline(timeout_s):
                exec(compile(source, "<agent>", "exec"), self.ns)
            err = None
        except BaseException:
            # Caught even when the program swallowed its own: section 16.6.
            err = traceback.format_exc(limit=6)

        created = {k: describe(k, self.ns[k]) for k in set(self.ns) - before
                   if not k.startswith("_")}
        self._evict_if_over_budget()
        return Execution(buf.getvalue()[-4000:], err, created,
                         (time.perf_counter() - t0) * 1000)
