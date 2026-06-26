# Device-side unit tests, run UNDER the unix-port micropython (not CPython).
#
# Covers disposer (L4), registry.transaction (L2/L3), registry.atomic_write +
# recover.sweep_tmp (L5), and the supervisor _Push accumulator. A tiny assert
# harness keeps this dependency-free on the board. Invoked by
# tests/test_device_unit.py via the unix port; exits non-zero on failure.

import sys

sys.path.insert(0, ".")  # device/ dir, so `import mpyhr.*` works

import asyncio  # noqa: E402

from mpyhr import recover, supervisor  # noqa: E402
from mpyhr import loader  # noqa: E402
from mpyhr.disposer import Disposer  # noqa: E402
from mpyhr.registry import Registry  # noqa: E402
from mpyhr import protocol  # noqa: E402

_passed = 0
_failed = 0


def check(cond, name):
    global _passed, _failed
    if cond:
        _passed += 1
        print("ok   - " + name)
    else:
        _failed += 1
        print("FAIL - " + name)


# --- Disposer (L4) ---------------------------------------------------------

def test_disposer_lifo_and_owner_filter():
    d = Disposer()
    order = []
    d.on_dispose("app", lambda: order.append("a1"))
    d.on_dispose("app", lambda: order.append("a2"))
    d.on_dispose("other", lambda: order.append("o1"))
    n = d.dispose("app")
    check(n == 2, "dispose returns count of fired undos")
    check(order == ["a2", "a1"], "undos fire in LIFO order")
    check(d.owners() == ["other"], "other owner untouched")


def test_disposer_error_isolation():
    d = Disposer()
    fired = []

    def boom():
        raise ValueError("x")

    d.on_dispose("app", lambda: fired.append("before"))
    d.on_dispose("app", boom)  # fires first (LIFO), must not stop the next
    d.on_dispose("app", lambda: fired.append("after"))
    # order fired: after, boom(raises, isolated), before
    d.dispose("app")
    check(fired == ["after", "before"], "error in one undo does not block others")


def test_disposer_redispose_is_empty():
    d = Disposer()
    d.on_dispose("app", lambda: None)
    d.dispose("app")
    check(d.dispose("app") == 0, "second dispose of same owner fires nothing")


# --- Registry.transaction (L2/L3) -----------------------------------------

def test_transaction_gates_reload():
    reg = Registry()
    check(not reg.reload_locked, "gate open initially")

    async def run():
        async with reg.transaction():
            check(reg.reload_locked, "gate closed inside transaction")
            async with reg.transaction():
                check(reg.reload_locked, "gate closed when nested")
            check(reg.reload_locked, "still closed after inner exit")
        check(not reg.reload_locked, "gate reopened after outer exit")

    asyncio.run(run())


def test_resource_built_once():
    reg = Registry()
    calls = []

    def factory():
        calls.append(1)
        return object()

    a = reg.resource("led", factory)
    b = reg.resource("led", factory)
    check(a is b, "resource returns same object across calls")
    check(len(calls) == 1, "factory runs exactly once")


# --- atomic_write + recover (L5) -------------------------------------------

def test_atomic_write_and_orphan_sweep():
    import os

    d = "_mpyhr_test_l5"
    try:
        os.mkdir(d)
    except OSError:
        pass
    path = d + "/data.bin"
    reg = Registry()
    reg.atomic_write(path, b"hello")
    f = open(path, "rb")
    check(f.read() == b"hello", "atomic_write produced the file")
    f.close()
    check("data.bin.tmp" not in os.listdir(d), "no .tmp left after success")

    # Simulate an interrupted write: a stray orphan .tmp on disk.
    f = open(d + "/half.bin.tmp", "wb")
    f.write(b"partial")
    f.close()
    removed = recover.sweep_tmp(d)
    check(len(removed) == 1, "sweep_tmp removed exactly the orphan")
    check("half.bin.tmp" not in os.listdir(d), "orphan tmp gone after sweep")
    check("data.bin" in os.listdir(d), "real file untouched by sweep")

    # cleanup
    for name in os.listdir(d):
        os.remove(d + "/" + name)
    os.rmdir(d)


# --- supervisor._Push accumulator ------------------------------------------

def test_push_roundtrip_ok():
    reg = Registry()
    written = {}
    reg.atomic_write = lambda p, data: written.__setitem__(p, data)
    push = supervisor._Push()
    data = b"print('hi')\n"
    push.begin(b"app.py")
    push.chunk(data[:5])
    push.chunk(data[5:])
    end = bytes([0, 0, 0, len(data), (protocol.crc16(data) >> 8) & 0xFF, protocol.crc16(data) & 0xFF])
    ack = push.finish(reg, end)
    check(ack == b"app.py\x00", "push ack reports success (status 0)")
    check(written.get("app.py") == data, "pushed bytes written via atomic_write")


def test_push_crc_mismatch_rejected():
    reg = Registry()
    written = {}
    reg.atomic_write = lambda p, data: written.__setitem__(p, data)
    push = supervisor._Push()
    data = b"xyz"
    push.begin(b"bad.py")
    push.chunk(data)
    end = bytes([0, 0, 0, len(data), 0xFF, 0xFF])  # wrong CRC
    ack = push.finish(reg, end)
    check(ack == b"bad.py\x01", "push ack reports failure (status 1) on CRC mismatch")
    check("bad.py" not in written, "nothing written on CRC mismatch")


# --- loader + disposer integration (L4 bedrock) ----------------------------

def _write(path, text):
    f = open(path, "w")
    f.write(text)
    f.close()


def test_loader_disposes_old_module_before_reimport():
    # Proves the ISR/callback-unregistration path: a reload runs the old
    # module's registered teardown BEFORE the new code loads, so a dangling
    # Pin.irq / Timer callback never survives into the next version.
    import os
    import sys as _sys

    d = "_mpyhr_test_l4"
    try:
        os.mkdir(d)
    except OSError:
        pass
    _sys.path.insert(0, d)
    # hotmod registers a disposer keyed to its own name and records into a
    # shared probe module (which is NOT reloaded) so the test can inspect order.
    mod_src = (
        "import mpyhr_l4_probe as probe\n"
        "def setup(resources, state):\n"
        "    v = probe.VERSION\n"
        "    probe.EVENTS.append('setup-' + v)\n"
        "    state['disposer'].on_dispose('hotmod',\n"
        "        lambda: probe.EVENTS.append('disposed-' + v))\n"
        "async def render(resources, state):\n"
        "    pass\n"
    )
    _write(d + "/mpyhr_l4_probe.py", "VERSION = 'v1'\nEVENTS = []\n")
    _write(d + "/hotmod.py", mod_src)

    import mpyhr_l4_probe as probe

    reg = Registry()
    reg.state["disposer"] = reg.disposer  # carry the handle in as data (rule #1)

    loader.reload_module(reg, "hotmod")
    check(probe.EVENTS == ["setup-v1"], "first load runs setup once")

    probe.VERSION = "v2"
    loader.reload_module(reg, "hotmod")
    check(
        probe.EVENTS == ["setup-v1", "disposed-v1", "setup-v2"],
        "reload disposes old module (v1) BEFORE running new setup (v2)",
    )

    for name in os.listdir(d):
        os.remove(d + "/" + name)
    os.rmdir(d)
    _sys.path.remove(d)


def run_all():
    g = globals()
    for name in sorted(g):
        if name.startswith("test_"):
            g[name]()
    print("\n%d passed, %d failed" % (_passed, _failed))
    sys.exit(1 if _failed else 0)


run_all()
