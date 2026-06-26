"""File watcher: detect saves, push changed files, trigger reload.

Uses watchdog for native FS events with a short debounce to coalesce the
multiple writes editors emit on a single save. Each settled change maps to a
device module + path via the project Config, pushes the bytes over the framed
link, then queues a reload.
"""

import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer


class _DebouncedHandler(FileSystemEventHandler):
    def __init__(self, on_change, debounce=0.12):
        self._on_change = on_change
        self._debounce = debounce
        self._pending = {}  # path -> timer
        self._lock = threading.Lock()

    def _schedule(self, path):
        if not path.endswith(".py"):
            return
        with self._lock:
            t = self._pending.get(path)
            if t:
                t.cancel()
            timer = threading.Timer(self._debounce, self._fire, args=(path,))
            self._pending[path] = timer
            timer.start()

    def _fire(self, path):
        with self._lock:
            self._pending.pop(path, None)
        self._on_change(path)

    def on_modified(self, event):
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_created(self, event):
        if not event.is_directory:
            self._schedule(event.src_path)


def push_and_reload(link, config, path, log=print):
    """Push one changed file and reload its module. Returns True on success."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        log("skip %s: %r" % (path, e))
        return False
    device_path = config.device_path_for(p)
    module = config.module_for(p)
    if not link.push_file(device_path, data):
        log("push FAILED: %s" % device_path)
        return False
    log("pushed %s" % device_path)
    link.reload(module)
    ev = link.wait_event("reloaded:" + module, timeout=5.0)
    if ev:
        log("reloaded %s" % module)
        return True
    log("reload of %s: no confirmation (check device log)" % module)
    return False


def watch(link, config, log=print):
    """Block, watching config.src_dir; push+reload on each settled save."""
    handler = _DebouncedHandler(
        lambda path: push_and_reload(link, config, path, log)
    )
    observer = Observer()
    observer.schedule(handler, str(config.src_dir), recursive=True)
    observer.start()
    log("watching %s (Ctrl-C to stop)" % config.src_dir)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
