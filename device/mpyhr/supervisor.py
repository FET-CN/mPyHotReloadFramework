# The supervisor: a never-restarting asyncio loop with an in-loop reload gate.
#
# Two tasks share the serial line:
#   control_task -- reads framed commands from stdin (async, yields to the loop)
#                   and only ever QUEUES a reload; it never swaps code itself.
#   app_task     -- runs the user module's render() one safe unit at a time, and
#                   at the top of each iteration (a frame/transaction boundary)
#                   applies any queued reload.
#
# Why this shape: a suspended coroutine's ip/sp point into old bytecode and
# cannot be migrated (constitution rule #1), so we never reload mid-operation.
# The gate also refuses to reload while reg.reload_locked (an open L2/L3
# transaction). A failed reload keeps the previous module live -- a bad edit
# must never take the loop down.

import asyncio
import sys

from . import loader, log, protocol, recover, registry

VERSION = "mpyhr-runtime/0.1.0"


class _Push:
    # Accumulates a file pushed over PUSH_BEGIN / PUSH_CHUNK / PUSH_END.
    def __init__(self):
        self.path = None
        self.buf = bytearray()

    def begin(self, payload):
        self.path = payload.decode("utf-8")
        self.buf = bytearray()

    def chunk(self, payload):
        if self.path is not None:
            self.buf += payload

    def finish(self, reg, payload):
        # payload: u32 total_len + u16 crc16 of the full file
        if self.path is None or len(payload) < 6:
            return self._ack(b"?", 1)
        total = (payload[0] << 24) | (payload[1] << 16) | (payload[2] << 8) | payload[3]
        crc_want = (payload[4] << 8) | payload[5]
        path = self.path
        data = bytes(self.buf)
        ok = (len(data) == total) and (protocol.crc16(data) == crc_want)
        if ok:
            try:
                reg.atomic_write(path, data)  # L5: copy-on-write + atomic rename
            except Exception as e:  # noqa: BLE001
                log.log("push write err: " + repr(e))
                ok = False
        self.path = None
        self.buf = bytearray()
        return self._ack(path.encode("utf-8"), 0 if ok else 1)

    @staticmethod
    def _ack(path_bytes, status):
        return path_bytes + bytes([status])


def _exc_text(e):
    try:
        import io

        buf = io.StringIO()
        sys.print_exception(e, buf)
        return buf.getvalue().encode("utf-8")
    except Exception:  # noqa: BLE001
        return repr(e).encode("utf-8")


async def control_task(reg, reader):
    push = _Push()
    while True:
        try:
            cmd, payload = await protocol.read_frame(reader)
        except EOFError:
            log.log("control: stdin closed")
            return
        if cmd == protocol.PING:
            protocol.write_frame(protocol.PONG, VERSION)
        elif cmd == protocol.PUSH_BEGIN:
            push.begin(payload)
        elif cmd == protocol.PUSH_CHUNK:
            push.chunk(payload)
        elif cmd == protocol.PUSH_END:
            protocol.write_frame(protocol.PUSH_ACK, push.finish(reg, payload))
        elif cmd == protocol.RELOAD:
            reg.reload_pending = payload.decode("utf-8")  # queue only
        elif cmd == protocol.GET_STATE:
            protocol.write_frame(protocol.STATE, repr(reg.state).encode("utf-8"))
        else:
            log.log("control: unknown cmd 0x%02x" % cmd)


def _apply_reload(reg):
    # Returns the (possibly new) module, or None if nothing to do.
    name = reg.reload_pending
    reg.reload_pending = None
    try:
        mod = loader.reload_module(reg, name)
        protocol.write_frame(protocol.EVENT, b"reloaded:" + name.encode("utf-8"))
        return mod
    except Exception as e:  # noqa: BLE001 -- bad edit must not crash the loop
        protocol.write_frame(protocol.RELOAD_RESULT, b"\x01" + _exc_text(e))
        log.log("reload failed, keeping previous module")
        return None


async def app_task(reg):
    entry = reg.config["entry"]
    mod = loader.reload_module(reg, entry)
    protocol.write_frame(protocol.EVENT, b"started:" + entry.encode("utf-8"))
    while True:
        # ---- RELOAD GATE: swap code only at a boundary, never inside a txn ----
        if reg.reload_pending and not reg.reload_locked:
            new_mod = _apply_reload(reg)
            if new_mod is not None:
                mod = new_mod
        # ---- one safe unit of work (one frame / one transaction) ----
        try:
            await mod.render(reg.resources, reg.state)
        except Exception as e:  # noqa: BLE001 -- a render error is reported, loop survives
            protocol.write_frame(protocol.RELOAD_RESULT, b"\x02" + _exc_text(e))
            await asyncio.sleep_ms(200)


async def main(entry="app"):
    reg = registry.Registry()
    reg.config["entry"] = entry
    recover.recover(reg)  # L5: sweep orphan .tmp before anything runs
    log.bind(reg)
    reader = asyncio.StreamReader(sys.stdin.buffer)
    asyncio.create_task(control_task(reg, reader))
    await app_task(reg)
