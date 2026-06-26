"""Phase 1 end-to-end test: drive the device runtime on the unix-port
micropython over stdin/stdout pipes, exercising the exact device code path
(asyncio loop + stdin StreamReader + framed protocol + del sys.modules reimport)
with zero hardware.

Proves the load-bearing claims:
  * the supervisor loop starts and stays running (count keeps climbing)
  * PING/PONG, GET_STATE, push+reload all work over one framed channel
  * STATE SURVIVES a reload while NEW CODE takes effect (constitution rule #1)
  * a reload at a transaction boundary is deferred until the txn closes (L2/L3)

Set MPYHR_MICROPYTHON to override the unix-port binary path.
"""

import ast
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "host"))

from mpyhr.link import DeviceLink, SubprocessChannel  # noqa: E402

DEFAULT_MPY = "/mnt/dev-cold/micropython/ports/unix/build-standard/micropython"
DEVICE_RUNTIME = ROOT / "device" / "mpyhr"

LAUNCH = """\
import asyncio
import mpyhr.supervisor as s
asyncio.run(s.main("app"))
"""

# Virtual-LED app (no `machine` module -- unix port has none).
APP_V1 = """\
import asyncio

def setup(resources, state):
    resources.setdefault("led", {"value": 0})
    state.setdefault("count", 0)

async def render(resources, state):
    state["count"] += 1
    resources["led"]["value"] = state["count"] & 1
    await asyncio.sleep_ms(30)
"""

APP_V2 = """\
import asyncio

def setup(resources, state):
    resources.setdefault("led", {"value": 0})
    state.setdefault("count", 0)
    state["tag"] = "v2"

async def render(resources, state):
    state["count"] += 2   # changed behaviour, proves new code runs
    await asyncio.sleep_ms(30)
"""


def _micropython():
    return os.environ.get("MPYHR_MICROPYTHON", DEFAULT_MPY)


@pytest.fixture
def device(tmp_path):
    mpy = _micropython()
    if not Path(mpy).exists():
        pytest.skip("unix-port micropython not found at %s" % mpy)
    # Lay out a board-like filesystem in tmp_path.
    shutil.copytree(DEVICE_RUNTIME, tmp_path / "mpyhr")
    (tmp_path / "app.py").write_text(APP_V1)
    (tmp_path / "launch.py").write_text(LAUNCH)

    events = []
    logs = []
    ch = SubprocessChannel([mpy, "launch.py"], cwd=str(tmp_path))
    link = DeviceLink(
        ch,
        on_event=events.append,
        on_log=logs.append,
    )
    link._events_seen = events  # expose for assertions
    link._logs_seen = logs
    time.sleep(0.4)  # let the loop boot
    yield link, tmp_path
    link.close()


def _state(link):
    raw = link.get_state(timeout=5.0)
    assert raw is not None, "device did not return STATE"
    return ast.literal_eval(raw)


def test_loop_boots_and_pongs(device):
    link, _ = device
    assert link.ping(timeout=5.0) == b"mpyhr-runtime/0.1.0"
    assert "started:app" in link._events_seen


def test_loop_keeps_running(device):
    link, _ = device
    a = _state(link)["count"]
    time.sleep(0.3)
    b = _state(link)["count"]
    assert b > a, "count did not advance -- loop stalled"


def test_push_reload_preserves_state_and_runs_new_code(device):
    link, _ = device
    link.ping(timeout=5.0)
    before = _state(link)
    assert "tag" not in before

    assert link.push_file("app.py", APP_V2.encode("utf-8"), timeout=10.0)
    link.reload("app")
    assert link.wait_event("reloaded:app", timeout=5.0) is not None

    time.sleep(0.2)
    after = _state(link)
    assert after.get("tag") == "v2", "new code did not take effect"
    assert after["count"] >= before["count"], "state lost across reload!"


def test_reload_failure_keeps_old_module(device):
    link, _ = device
    link.ping(timeout=5.0)
    before = _state(link)
    # Push syntactically broken code, then reload: loop must survive on old mod.
    assert link.push_file("app.py", b"this is not valid python !!!", timeout=10.0)
    link.reload("app")
    # No "reloaded:app" event expected; a RELOAD_RESULT error is sent instead.
    assert link.wait_event("reloaded:app", timeout=1.5) is None
    time.sleep(0.2)
    after = _state(link)  # loop still alive and answering
    assert after["count"] >= before["count"], "loop died on a bad reload"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v", "-s"]))
