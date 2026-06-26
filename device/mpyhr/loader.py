# Module hot-swap: del sys.modules + reimport + rebind.
#
# Sequence (order matters):
#   1. dispose(owner)        -- tear down L4 hazards BEFORE the old code vanishes
#   2. del sys.modules[name] -- drop the cache so the next import recompiles the
#                               freshly-pushed source from the filesystem
#   3. __import__(name)      -- compile + execute the new module top-level
#   4. mod.setup(res, state) -- rebind: idempotent resources + the live state
#
# The supervisor only ever calls this at a frame/transaction boundary, so the
# old module is never executing when we drop it (constitution rule #2).

import sys

from . import log


def reload_module(reg, modname):
    """Reload `modname` and run its setup(resources, state). Returns the module.

    Raises on import/setup failure -- the caller (supervisor) keeps the old
    module live so a bad edit never takes the loop down.
    """
    reg.disposer.dispose(modname)
    if modname in sys.modules:
        del sys.modules[modname]
    __import__(modname)
    mod = sys.modules[modname]  # resolves dotted names too
    setup = getattr(mod, "setup", None)
    if setup is not None:
        setup(reg.resources, reg.state)
    else:
        log.log("warn: %s has no setup()" % modname)
    return mod
