"""Project configuration: mpyhr.toml loader.

A project directory contains an `mpyhr.toml` describing how to reach the board
and where the app source lives:

    port = "/dev/ttyUSB0"   # serial device (or "unix" for the unix-port test loop)
    baud = 115200
    src = "."               # local dir whose .py files map to device modules
    entry = "app"           # entry module the supervisor runs

Uses the stdlib tomllib (py3.11+). Missing keys fall back to defaults.
"""

import tomllib
from pathlib import Path

DEFAULTS = {
    "port": None,
    "baud": 115200,
    "src": ".",
    "entry": "app",
}

CONFIG_NAME = "mpyhr.toml"


class Config:
    def __init__(self, data, root):
        self.root = Path(root)
        self.port = data.get("port", DEFAULTS["port"])
        self.baud = int(data.get("baud", DEFAULTS["baud"]))
        self.src = data.get("src", DEFAULTS["src"])
        self.entry = data.get("entry", DEFAULTS["entry"])

    @property
    def src_dir(self):
        return (self.root / self.src).resolve()

    def module_for(self, path):
        """Map a local .py path to a device module name (dotted, no .py)."""
        rel = Path(path).resolve().relative_to(self.src_dir)
        parts = list(rel.with_suffix("").parts)
        return ".".join(parts)

    def device_path_for(self, path):
        """Map a local .py path to the on-device filesystem path."""
        rel = Path(path).resolve().relative_to(self.src_dir)
        return str(rel).replace("\\", "/")

    @classmethod
    def load(cls, root="."):
        root = Path(root)
        cfg_path = root / CONFIG_NAME
        data = {}
        if cfg_path.exists():
            with open(cfg_path, "rb") as f:
                data = tomllib.load(f)
        return cls(data, root)
