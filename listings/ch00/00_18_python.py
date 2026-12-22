import asyncio
import time

async def fetch(name: str, seconds: float) -> str:
    await asyncio.sleep(seconds)  # stands in for a slow network call
    return f"{name} arrived"

async def main() -> None:
    start = time.perf_counter()
    first = await fetch("invoice", 1.0)
    second = await fetch("ticket history", 1.0)
    print(first, "|", second, f"| {time.perf_counter() - start:.1f} s")

    start = time.perf_counter()
    both = await asyncio.gather(fetch("invoice", 1.0), fetch("ticket history", 1.0))
    print(both, f"| {time.perf_counter() - start:.1f} s")

asyncio.run(main())
