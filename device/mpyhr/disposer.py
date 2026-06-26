# Level-4 teardown registry: the anti-crash bedrock.
#
# Anything that would CRASH on reload if left dangling -- Pin.irq handlers,
# Timer callbacks, micropython.schedule queue entries, background tasks holding
# native coroutine pointers into old bytecode -- must register an undo here.
# The loader calls dispose(owner) BEFORE dropping a module from sys.modules, so
# the hardware ISR / scheduler never references a function object that the GC is
# about to reclaim.

from . import log


class Disposer:
    def __init__(self):
        self._undos = []  # list of (owner, callable)

    def on_dispose(self, owner, fn):
        """Register fn() to run when `owner` is disposed (before its reload)."""
        self._undos.append((owner, fn))

    def dispose(self, owner):
        """Run + remove all undos for `owner`. Errors are isolated, not raised.

        Undos run in reverse registration order (LIFO) so teardown mirrors
        setup -- the last thing wired up is the first torn down.
        """
        kept = []
        mine = []
        for entry in self._undos:
            if entry[0] == owner:
                mine.append(entry)
            else:
                kept.append(entry)
        self._undos = kept
        for _, fn in reversed(mine):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 -- isolation is the point
                log.log("dispose err: " + repr(e))
        return len(mine)

    def owners(self):
        seen = []
        for owner, _ in self._undos:
            if owner not in seen:
                seen.append(owner)
        return seen
