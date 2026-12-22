"""agent.py: the reference implementation, version 1 (naive).

Version 1 is the thing you build first. Section 11.5 breaks it, section 11.6
hardens it, and every later chapter extends the hardened version.
"""
from dataclasses import dataclass, field
from model import Message, complete          # Chapter 9
from tools import ToolRegistry


@dataclass
class Result:
    answer: str | None
    steps: int
    stopped_because: str                     # "answered" | "budget" | "error"
    messages: list[Message] = field(default_factory=list)


class Agent:
    def __init__(self, instructions: str, registry: ToolRegistry,
                 model: str, max_steps: int = 20):
        self.instructions = instructions
        self.registry = registry
        self.model = model
        self.max_steps = max_steps

    def run(self, task: str) -> Result:
        messages = [
            Message(role="system", content=self.instructions),
            Message(role="user", content=task),
        ]

        for step in range(1, self.max_steps + 1):
            completion = complete(
                model=self.model,
                messages=messages,
                tools=self.registry.definitions(),
            )
            messages.append(completion.message)

            if not completion.message.tool_calls:
                return Result(answer=completion.message.content, steps=step,
                              stopped_because="answered", messages=messages)

            for call in completion.message.tool_calls:
                observation = self.registry.execute(call)
                messages.append(Message(role="tool",
                                        tool_call_id=call.id,
                                        content=observation))

        return Result(answer=None, steps=self.max_steps,
                      stopped_because="budget", messages=messages)
