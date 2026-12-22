async def dispatch(self, task: WorkerTask) -> WorkerResult:
    raw = await self.run_worker(task)
    try:
        value = task.output_schema.model_validate(raw.value)
    except ValidationError as e:
        raw = await self.retry_with_feedback(task, e.errors())   # one retry
        value = task.output_schema.model_validate(raw.value)     # or fail loudly
    if raw.spend.usd > task.budget.usd * 1.1:
        self.metrics.inc("worker.budget_overrun")                # section 43.5
    return WorkerResult(..., value=value)
