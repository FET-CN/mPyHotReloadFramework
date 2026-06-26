import asyncio
from machine import Pin, I2C
import ssd1306


def setup(resources, state):
    # I2C + display built ONCE; the panel's GDDRAM and config survive reloads.
    if "oled" not in resources:
        i2c = I2C(0, scl=Pin(22), sda=Pin(21))
        resources["oled"] = ssd1306.SSD1306_I2C(128, 64, i2c)
    state.setdefault("count", 0)


async def render(resources, state):
    oled = resources["oled"]
    state["count"] += 1
    # One whole frame is composed in the framebuffer, then show() pushes it
    # atomically. A reload only ever lands between show() calls -> no torn frame.
    oled.fill(0)
    oled.text("mpyhr HMR", 0, 0)
    oled.text("count: %d" % state["count"], 0, 24)
    oled.show()
    await asyncio.sleep_ms(200)
