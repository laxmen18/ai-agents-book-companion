"""proptest.py: property-based testing, small enough to read (section 44.5).

This repository takes no dependencies, so this is the idea and not the
tool. Use Hypothesis for real work: it generates better, shrinks better and
remembers what it found.

An example is a list of integers, and nothing else. The test turns each
integer into a decision ("which of the things that are legal right now
happens next?") by taking it modulo the number of choices it has. Two
things follow, and they are the reasons to do it this way. Every list of
integers is a valid test, so the generator cannot produce an example the
system rejects at its first step. And an example can be made smaller by
deleting integers or lowering them without ever becoming invalid, so a
failure can be shrunk mechanically.
"""
from __future__ import annotations

import random
from typing import Callable


class Falsified(AssertionError):
    def __init__(self, seed, index: int, example: list[int], error: BaseException):
        super().__init__(f"falsified by example {index} of seed {seed!r}, shrunk to "
                         f"{example}: {type(error).__name__}: {error}")
        self.seed, self.index, self.example, self.error = seed, index, example, error


def _failure(check: Callable[[list[int]], None], example: list[int]) -> BaseException | None:
    try:
        check(list(example))
    except Exception as exc:
        return exc
    return None


def shrink(check, example: list[int], error: BaseException) -> tuple[list[int], BaseException]:
    """A smaller example that still fails. Delete runs of choices, halving
    the run length each pass; then lower each choice that is left; and go
    round again until a whole round changes nothing, because a choice that
    has been lowered to nothing can often then be deleted."""
    while True:
        before = list(example)
        n = max(1, len(example) // 2)
        while n >= 1:
            i = 0
            while i < len(example):
                candidate = example[:i] + example[i + n:]
                failed = _failure(check, candidate)
                if failed is not None:
                    example, error = candidate, failed
                else:
                    i += n
            n //= 2
        for i in range(len(example)):
            for smaller in (0, example[i] // 2, example[i] - 1):
                if 0 <= smaller < example[i]:
                    candidate = example[:i] + [smaller] + example[i + 1:]
                    failed = _failure(check, candidate)
                    if failed is not None:
                        example, error = candidate, failed
                        break
        if example == before:
            return example, error


def forall(check: Callable[[list[int]], None], *, runs: int = 200, max_len: int = 60,
           seed=0, shrinking: bool = True) -> None:
    """Call `check` on `runs` random choice sequences. If one fails, shrink
    it and raise Falsified, which names the seed and prints the example:
    paste it into a named test (44.5.1)."""
    for index in range(runs):
        rng = random.Random(f"{seed}:{index}")
        example = [rng.randrange(1_000) for _ in range(rng.randint(1, max_len))]
        error = _failure(check, example)
        if error is None:
            continue
        if shrinking:
            example, error = shrink(check, example, error)
        raise Falsified(seed, index, example, error) from error


class Choices:
    """Reads decisions off an example. When the example runs out, every
    further decision is the first option, so a shrunk example ends quietly."""

    def __init__(self, example: list[int]):
        self.example, self.at = example, 0

    def __bool__(self) -> bool:
        return self.at < len(self.example)

    def pick(self, options: list):
        value = self.example[self.at] if self.at < len(self.example) else 0
        self.at += 1
        return options[value % len(options)]
