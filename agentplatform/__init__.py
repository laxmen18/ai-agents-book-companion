"""agentplatform: Part XIX's agent platform (Chapters 96 to 104).

The book's tree in section 96.7 is rooted at `platform/`; here the package is
`agentplatform`, because `platform` is a module of Python's standard library.

Each plane is a subpackage, built in its chapter's stage:

    sdk/        what product teams import: AgentConfig and its loader   (96)
    gateway/    the model gateway                                         (97)
    kernel/     the agent kernel: loop, executor, budgets, commit_step    (98)
    tools/      the tool plane: registry, selector, executor              (99)
    memory/     sessions, memory, retrieval, the context assembler        (100)
    security/   identity, broker, policy engine, approvals, audit         (101)
    observe/    trace pipeline, cost views, the regression gate           (102)
    api/        the run service (Python) and the edge (TypeScript)        (103)
    deploy/     manifests, chaos scripts, the canary controller           (104)

Postgres in the book is SQLite here (one file, or memory), as in Chapter 39's
store; section B.10 lists what that changes. Python 3.11 or later.
"""
import sys

SUPPORTED = sys.version_info >= (3, 11)          # Chapter 41's CancelScope is used throughout
