def commit_step(self, run_id: str, epoch: int, transition) -> None:
    rows = self.db.execute(
        "UPDATE runs SET ... WHERE run_id = %s AND lease_epoch = %s",
        (run_id, epoch)).rowcount
    if rows == 0:
        raise LeaseLost(run_id)      # section 38.3: stop, do not retry
