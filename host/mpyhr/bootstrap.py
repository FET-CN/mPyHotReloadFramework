"""Bootstrap: deploy the device runtime and start the supervisor loop.

This is the ONE place we legitimately hold raw REPL: we use mpremote's
SerialTransport to copy device/mpyhr/*.py to the board, write a main.py that
launches the loop, then soft-reset into it. After that the board owns the line
and all traffic is framed (see link.py) -- we never re-enter raw REPL unless the
user redeploys.
"""

from pathlib import Path

# device runtime files live alongside the host package, two dirs up.
RUNTIME_DIR = Path(__file__).resolve().parent.parent.parent / "device" / "mpyhr"

RUNTIME_FILES = [
    "__init__.py",
    "protocol.py",
    "log.py",
    "disposer.py",
    "registry.py",
    "loader.py",
    "recover.py",
    "supervisor.py",
]

MAIN_TEMPLATE = """\
import asyncio
import mpyhr.supervisor as s
asyncio.run(s.main({entry!r}))
"""


def deploy(transport, entry="app", app_files=None, on_progress=None):
    """Copy runtime + app files to the board over an open raw-REPL transport.

    `transport` is a connected mpremote SerialTransport already in raw REPL.
    `app_files` is a list of (device_path, bytes) for the user's app.
    """
    log = on_progress or (lambda m: None)

    # Ensure the mpyhr package dir exists on the device.
    try:
        transport.fs_mkdir("mpyhr")
    except Exception:
        pass  # already exists

    for name in RUNTIME_FILES:
        data = (RUNTIME_DIR / name).read_bytes()
        transport.fs_writefile("mpyhr/" + name, data)
        log("deployed mpyhr/" + name)

    for device_path, data in (app_files or []):
        transport.fs_writefile(device_path, data)
        log("deployed " + device_path)

    main_src = MAIN_TEMPLATE.format(entry=entry).encode("utf-8")
    transport.fs_writefile("main.py", main_src)
    log("deployed main.py (entry=%s)" % entry)


def collect_app_files(config):
    """Read all .py under the configured src dir as (device_path, bytes)."""
    files = []
    for path in sorted(config.src_dir.rglob("*.py")):
        files.append((config.device_path_for(path), path.read_bytes()))
    return files
