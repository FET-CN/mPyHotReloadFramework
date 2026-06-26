# Framed logging for the device runtime.
#
# log(msg) emits a LOG frame so host can cleanly separate runtime diagnostics
# from app print() output (which travels as raw text). Until a Registry binds
# itself, messages are buffered so nothing emitted during early boot is lost.

from . import protocol

_buffered = []
_bound = False


def bind(reg):
    """Enable framed log output. Flushes anything buffered during boot."""
    global _bound
    _bound = True
    for msg in _buffered:
        _emit(msg)
    _buffered.clear()
    reg.log = log  # convenience handle for app code


def _emit(msg):
    try:
        protocol.write_frame(protocol.LOG, msg)
    except Exception:  # noqa: BLE001 -- logging must never crash the loop
        pass


def log(msg):
    if not isinstance(msg, str):
        msg = str(msg)
    if _bound:
        _emit(msg)
    else:
        _buffered.append(msg)
