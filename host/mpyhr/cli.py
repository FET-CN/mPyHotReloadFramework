"""mpyhr command-line interface.

Commands:
  init                 scaffold mpyhr.toml + app.py in the current dir
  deploy               copy runtime+app to the board and start the loop (raw REPL)
  watch                live HMR: watch src, push+reload on save
  push  <file>         one-shot push of a single file
  reload <module>      one-shot reload of a module already on the device
  monitor              read-only stream of device LOG/EVENT + raw text
  state                fetch repr(state) from the running device

Connection: a real board (config.port) is opened via mpremote's SerialTransport
for deploy (raw REPL), then handed to a framed DeviceLink for everything else.
"""

import argparse
import sys
import time

from . import bootstrap, watcher
from .config import CONFIG_NAME, Config
from .link import DeviceLink, SerialChannel


SCAFFOLD_TOML = """\
port = "/dev/ttyUSB0"
baud = 115200
src = "."
entry = "app"
"""

SCAFFOLD_APP = '''\
import asyncio
from machine import Pin


def setup(resources, state):
    # Built once, reused across every reload -- the pin keeps its state.
    if "led" not in resources:
        resources["led"] = Pin(2, Pin.OUT)
    state.setdefault("count", 0)


async def render(resources, state):
    led = resources["led"]
    state["count"] += 1
    led.value(state["count"] & 1)   # edit this line / the period, save, watch it hot-swap
    await asyncio.sleep_ms(500)
'''


def _err(msg):
    print("error: " + msg, file=sys.stderr)
    return 1


def cmd_init(args):
    import os

    if os.path.exists(CONFIG_NAME):
        return _err("%s already exists" % CONFIG_NAME)
    with open(CONFIG_NAME, "w") as f:
        f.write(SCAFFOLD_TOML)
    if not os.path.exists("app.py"):
        with open("app.py", "w") as f:
            f.write(SCAFFOLD_APP)
    print("created %s and app.py" % CONFIG_NAME)
    return 0


def _open_serial_transport(config):
    from mpremote.transport_serial import SerialTransport

    if not config.port:
        raise SystemExit(_err("no port configured (set `port` in mpyhr.toml)"))
    return SerialTransport(config.port, baudrate=config.baud)


def cmd_deploy(args):
    config = Config.load()
    transport = _open_serial_transport(config)
    transport.enter_raw_repl(soft_reset=True)
    try:
        app_files = bootstrap.collect_app_files(config)
        bootstrap.deploy(transport, entry=config.entry, app_files=app_files,
                         on_progress=print)
    finally:
        transport.exit_raw_repl()
        transport.close()
    print("deployed; the device is now running the supervisor loop.")
    print("run `mpyhr watch` to start hot-reloading.")
    return 0


def _open_link(config):
    transport = _open_serial_transport(config)
    # Don't enter raw REPL: the loop is already running and owns the line.
    channel = SerialChannel(transport.serial)
    link = DeviceLink(
        channel,
        on_text=lambda b: sys.stdout.buffer.write(b) or sys.stdout.buffer.flush(),
        on_event=lambda s: print("[event] " + s),
        on_log=lambda s: print("[log] " + s),
    )
    return link


def cmd_watch(args):
    config = Config.load()
    link = _open_link(config)
    if link.ping(timeout=3.0) is None:
        print("warning: no PONG from device; is the loop running? (try `mpyhr deploy`)")
    try:
        watcher.watch(link, config)
    finally:
        link.close()
    return 0


def cmd_push(args):
    config = Config.load()
    link = _open_link(config)
    try:
        ok = watcher.push_and_reload(link, config, args.file)
    finally:
        link.close()
    return 0 if ok else 1


def cmd_reload(args):
    config = Config.load()
    link = _open_link(config)
    try:
        link.reload(args.module)
        ev = link.wait_event("reloaded:" + args.module, timeout=5.0)
        print("reloaded" if ev else "no confirmation")
    finally:
        link.close()
    return 0


def cmd_monitor(args):
    config = Config.load()
    link = _open_link(config)
    print("monitoring (Ctrl-C to stop)")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        link.close()
    return 0


def cmd_state(args):
    config = Config.load()
    link = _open_link(config)
    try:
        state = link.get_state(timeout=3.0)
        print(state if state is not None else "(no response)")
    finally:
        link.close()
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="mpyhr", description="MicroPython hot-reload framework")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="scaffold mpyhr.toml + app.py")
    sub.add_parser("deploy", help="deploy runtime + app, start the loop")
    sub.add_parser("watch", help="live hot-reload on save")
    pp = sub.add_parser("push", help="push a single file + reload")
    pp.add_argument("file")
    pr = sub.add_parser("reload", help="reload a module already on device")
    pr.add_argument("module")
    sub.add_parser("monitor", help="stream device log/output")
    sub.add_parser("state", help="fetch device state")
    return p


_DISPATCH = {
    "init": cmd_init,
    "deploy": cmd_deploy,
    "watch": cmd_watch,
    "push": cmd_push,
    "reload": cmd_reload,
    "monitor": cmd_monitor,
    "state": cmd_state,
}


def main(argv=None):
    args = build_parser().parse_args(argv)
    return _DISPATCH[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
