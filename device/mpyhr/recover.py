# Level-5 boot recovery: keep persistent storage from carrying forward a
# half-written file across reloads / power loss.
#
# atomic_write() writes to "<path>.tmp" then renames. If an interruption hit
# between those steps, an orphan .tmp survives on flash forever. recover()
# sweeps them on startup so the live filesystem only ever exposes complete
# files. Run it before the app loop starts.

import os

from . import log


def _join(d, name):
    if d == "" or d == "/":
        return d + name if d == "/" else name
    return d + "/" + name


def sweep_tmp(root="."):
    """Delete orphaned *.tmp files under `root` (non-recursive by default).

    Returns the list of removed paths. Used by recover() and testable directly.
    """
    removed = []
    try:
        entries = os.listdir(root)
    except OSError:
        return removed
    for name in entries:
        if name.endswith(".tmp"):
            path = _join(root, name)
            try:
                os.remove(path)
                removed.append(path)
            except OSError as e:
                log.log("recover: could not remove %s: %r" % (path, e))
    return removed


def recover(reg, root="."):
    """Run all boot-time recovery steps. Currently: orphan .tmp sweep."""
    removed = sweep_tmp(root)
    if removed:
        log.log("recover: swept %d orphan tmp file(s)" % len(removed))
    return removed
