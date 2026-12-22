@dataclass
class SleepingTask:
    task_id: str
    wake_at: datetime | None
    wake_on: list[EventPattern]          # "reply in thread T", "event E confirmed"
    intent: str                          # "remind Priya about the contract"
    assumptions: list[Check]             # conditions that must still hold
    on_invalid: Literal["drop", "ask", "notify"]

async def on_wake(task: SleepingTask, world: World) -> Outcome:
    failed = [c for c in task.assumptions if not await c.holds(world)]
    if failed:
        if task.on_invalid == "drop":
            return Outcome.dropped(reasons=failed)
        return Outcome.ask_user(task, reasons=failed)
    return await act_on(task, world)     # the task's own action, now
