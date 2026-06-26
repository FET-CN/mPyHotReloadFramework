import asyncio
from machine import Pin


def setup(resources, state):
    # Built once, reused across every reload -- the LED keeps its electrical state.
    if "led" not in resources:
        resources["led"] = Pin(2, Pin.OUT)
    state.setdefault("count", 0)


async def render(resources, state):
    led = resources["led"]
    state["count"] += 1
    led.value(state["count"] & 1)
    # Edit this period (e.g. 500 -> 100), save: the blink speeds up on the next
    # frame, the LED never goes dark mid-swap, and `count` keeps climbing.
    await asyncio.sleep_ms(500)
