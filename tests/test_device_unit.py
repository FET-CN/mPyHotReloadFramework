"""Run the device-side unit tests (device_unit_mpy.py) under the unix-port
micropython, surfaced as a single pytest case. Skips cleanly if the binary
isn't available so the pure-CPython suite still runs anywhere.

Override the binary with MPYHR_MICROPYTHON=/path/to/micropython.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
DEVICE_DIR = ROOT / "device"
DEFAULT_MPY = "/mnt/dev-cold/micropython/ports/unix/build-standard/micropython"


def _micropython():
    return os.environ.get("MPYHR_MICROPYTHON", DEFAULT_MPY)


def test_device_units_on_unix_port():
    mpy = _micropython()
    if not Path(mpy).exists():
        pytest.skip("unix-port micropython not found at %s" % mpy)
    script = ROOT / "tests" / "device_unit_mpy.py"
    proc = subprocess.run(
        [mpy, str(script)],
        cwd=str(DEVICE_DIR),  # so `import mpyhr.*` resolves
        capture_output=True,
        text=True,
        timeout=30,
    )
    # Echo the device harness output so failures are legible in pytest -s.
    print(proc.stdout)
    if proc.stderr:
        print(proc.stderr)
    assert proc.returncode == 0, "device unit tests failed:\n%s\n%s" % (
        proc.stdout,
        proc.stderr,
    )
