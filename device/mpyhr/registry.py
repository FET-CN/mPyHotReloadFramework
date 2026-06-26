# Persistent spine of the device runtime + the L2/L3/L5 safety primitives.
#
#   resources : hardware objects (Pin/SPI/I2C/OLED) -- built ONCE, reused across
#               every reload. This is what makes peripherals survive hot-swap.
#   state     : plain data that must outlive a reload. Constitution rule #1:
#               anything you want to carry across a reload lives here, never in
#               a coroutine's execution position.
#
# The reload gate (in supervisor) only swaps code when reload_pending is set AND
# reload_locked is False. transaction() closes that gate for the duration of an
# uninterruptible chained op (L2) or a whole connection (L3).

import os

from .disposer import Disposer


class _Txn:
    # async context manager: holding it keeps the reload gate shut.
    def __init__(self, reg):
        self._reg = reg

    async def __aenter__(self):
        self._reg._txn_depth += 1
        return self._reg

    async def __aexit__(self, exc_type, exc, tb):
        self._reg._txn_depth -= 1
        return False


class Registry:
    def __init__(self):
        self.resources = {}
        self.state = {}
        self.disposer = Disposer()
        self.reload_pending = None  # module name queued for reload, or None
        self._txn_depth = 0
        self.config = {}
        self.log = None  # set by log.bind()

    def resource(self, name, factory):
        """Get-or-build a hardware resource. The factory runs at most once."""
        if name not in self.resources:
            self.resources[name] = factory()
        return self.resources[name]

    # --- L2 / L3: defer reload until a chained op / connection completes -----
    def transaction(self):
        """`async with reg.transaction():` -- reload is held off until exit."""
        return _Txn(self)

    @property
    def reload_locked(self):
        return self._txn_depth > 0

    # --- L5: copy-on-write + atomic rename -----------------------------------
    def atomic_write(self, path, data):
        """Write `data` to `path` durably: never leaves a half-written file.

        Write to path.tmp, flush+close (forces the FS sync), then rename over
        the target. On littlefs/FAT the rename is a single directory commit, so
        any interruption leaves either the old complete file or the new one --
        never a torn mix. recover() sweeps orphaned .tmp files on next boot.
        """
        tmp = path + ".tmp"
        f = open(tmp, "wb")
        try:
            if isinstance(data, str):
                data = data.encode("utf-8")
            f.write(data)
            f.flush()
        finally:
            f.close()
        os.rename(tmp, path)
