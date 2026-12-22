async def complete(self, result: WorkerResult) -> None:
    await self.store.write_result(self.run_id, self.subtask_id, result)  # durable
    await self.notify(self.supervisor_id)        # best effort; may be nobody
