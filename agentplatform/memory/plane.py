"""plane.py: the memory and retrieval plane as the kernel sees it (96.5.1).

`MemoryPlaneService` implements `MemoryPlane`: `session`, `recall`,
`retrieve` (permission-filtered) and `propose_memory` (asynchronous). The
session is returned whole, with each turn's permission tags; the assembler,
which knows the run's current capability, withholds what the reader may
not see.
"""
from __future__ import annotations

from agentplatform.memory.memory import MemoryCandidate, MemoryItem, MemoryService
from agentplatform.memory.retrieval import Passage, RetrievalService
from agentplatform.memory.session import SessionStore, SessionView

class MemoryPlaneService:
    def __init__(self, sessions: SessionStore, memory: MemoryService, retrieval: RetrievalService):
        self.sessions, self.memory, self.retrieval = sessions, memory, retrieval

    async def session(self, run_id: str) -> SessionView:
        """`run_id` in section 96.5.1's signature names the session the run belongs to."""
        return self.sessions.read(run_id, None)

    async def recall(self, principal: str, product: str, query: str, k: int) -> list[MemoryItem]:
        return await self.memory.recall(principal, product, query, k)

    async def retrieve(self, principal: str, corpus: str, query: str, k: int) -> list[Passage]:
        return await self.retrieval.retrieve(principal, corpus, query, k)

    async def propose_memory(self, item: MemoryCandidate, ctx) -> None:
        await self.memory.propose_memory(item, ctx)
