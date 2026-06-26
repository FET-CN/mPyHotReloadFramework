"""DeviceLink: the host's connection to a running device runtime.

Two transports, one framed-protocol API on top:

  * SerialChannel    -- a real board over USB serial (pyserial).
  * SubprocessChannel -- the unix-port micropython running the runtime, with the
                         control channel on its stdin/stdout pipes. This is what
                         makes the whole pipeline testable with zero hardware.

The bootstrap step (deploy runtime files, start the loop) uses mpremote's
SerialTransport raw-REPL API directly -- see bootstrap.py. Once the loop runs,
the board owns the line and ALL traffic is framed; DeviceLink never re-enters
raw REPL unless you redeploy.
"""

import subprocess
import threading
import time

from . import protocol


class SubprocessChannel:
    """Control channel over a child process's stdin/stdout (unix-port testing)."""

    def __init__(self, argv, cwd=None):
        self.proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

    def write(self, data):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def read(self, n):
        return self.proc.stdout.read(n)  # may return fewer; read1-style

    def read_available(self):
        # Non-portable blocking read of one byte; used by the reader thread.
        return self.proc.stdout.read(1)

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


class SerialChannel:
    """Control channel over a pyserial handle (real hardware)."""

    def __init__(self, serial_handle):
        self.serial = serial_handle

    def write(self, data):
        self.serial.write(data)

    def read_available(self):
        # Block for at least one byte, then drain what's buffered.
        b = self.serial.read(1)
        return b

    def close(self):
        try:
            self.serial.close()
        except Exception:
            pass


class DeviceLink:
    """Framed control channel with a background reader that demuxes frames/text.

    Frame events are dispatched to per-command waiters and optional callbacks;
    raw (non-frame) bytes go to on_text (device print() / banners).
    """

    def __init__(self, channel, on_text=None, on_event=None, on_log=None):
        self.channel = channel
        self.on_text = on_text or (lambda b: None)
        self.on_event = on_event or (lambda s: None)
        self.on_log = on_log or (lambda s: None)
        self._decoder = protocol.FrameDecoder()
        self._inbox = {}  # cmd -> list of payloads received
        self._events = []  # EVENT strings, in arrival order
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    # --- outbound ----------------------------------------------------------
    def send(self, cmd, payload=b""):
        self.channel.write(protocol.encode_frame(cmd, payload))

    # --- inbound -----------------------------------------------------------
    def _read_loop(self):
        while not self._stop.is_set():
            try:
                chunk = self.channel.read_available()
            except Exception:
                break
            if not chunk:
                if self._stop.is_set():
                    break
                continue
            for ev in self._decoder.feed(chunk):
                if ev[0] == "text":
                    self.on_text(ev[1])
                else:
                    _, cmd, payload = ev
                    self._dispatch(cmd, payload)

    def _dispatch(self, cmd, payload):
        if cmd == protocol.LOG:
            self.on_log(payload.decode("utf-8", "replace"))
            return
        if cmd == protocol.EVENT:
            s = payload.decode("utf-8", "replace")
            with self._lock:
                self._events.append(s)
            self.on_event(s)
            return
        with self._lock:
            self._inbox.setdefault(cmd, []).append(payload)

    def wait_for(self, cmd, timeout=5.0):
        """Block until a frame with `cmd` arrives; return its payload or None."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                q = self._inbox.get(cmd)
                if q:
                    return q.pop(0)
            time.sleep(0.005)
        return None

    # --- high-level ops ----------------------------------------------------
    def ping(self, timeout=5.0):
        self.send(protocol.PING)
        return self.wait_for(protocol.PONG, timeout)

    def push_file(self, device_path, data, timeout=10.0, chunk=1024):
        """Transfer a file to the running device (loop keeps running)."""
        self.send(protocol.PUSH_BEGIN, device_path.encode("utf-8"))
        for i in range(0, len(data), chunk):
            self.send(protocol.PUSH_CHUNK, data[i:i + chunk])
        end = len(data).to_bytes(4, "big") + protocol.crc16(data).to_bytes(2, "big")
        self.send(protocol.PUSH_END, end)
        ack = self.wait_for(protocol.PUSH_ACK, timeout)
        if ack is None:
            return False
        # ack = path bytes + status byte
        return ack[-1] == 0

    def reload(self, module):
        self.send(protocol.RELOAD, module.encode("utf-8"))

    def wait_event(self, prefix, timeout=5.0):
        """Block until an EVENT string starting with `prefix` arrives."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                for i, ev in enumerate(self._events):
                    if ev.startswith(prefix):
                        return self._events.pop(i)
            time.sleep(0.005)
        return None

    def get_state(self, timeout=5.0):
        self.send(protocol.GET_STATE)
        payload = self.wait_for(protocol.STATE, timeout)
        return payload.decode("utf-8", "replace") if payload else None

    def close(self):
        self._stop.set()
        self.channel.close()
