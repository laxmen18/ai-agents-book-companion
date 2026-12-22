import asyncio

async def slow_billing_api() -> str:
    await asyncio.sleep(3)  # the far side is having a bad day
    return "200 OK"

async def main() -> None:
    try:
        reply = await asyncio.wait_for(slow_billing_api(), timeout=0.5)
        print(reply)
    except TimeoutError:
        print("gave up after 0.5 s; the refund may or may not have happened")

asyncio.run(main())
