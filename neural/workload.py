"""Exclusive per-installation compute/maintenance lease, released by the OS."""
from contextlib import contextmanager
from functools import wraps
import os
from pathlib import Path
from threading import local

from chessai_version import ROOT

_local = local()

class WorkloadBusy(RuntimeError):
    pass

@contextmanager
def workload_lock(root: Path = ROOT):
    """Nested calls in the owning thread are allowed; other processes/threads fail.
    The lock file is persistent intentionally; never delete it to unlock a task.
    """
    root = Path(root).resolve()
    key = root / 'config' / 'workload.lock'
    held = getattr(_local, 'held', set())
    if key in held:
        yield
        return
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open('a+b') as handle:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WorkloadBusy('ChessAI: другой вычислительный процесс уже работает. Остановите его перед запуском.') from exc
        _local.held = held | {key}
        try:
            yield
        finally:
            _local.held = held
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)

def workload_busy(root: Path = ROOT) -> bool:
    try:
        with workload_lock(root):
            return False
    except WorkloadBusy:
        return True

def exclusive_workload(fn):
    @wraps(fn)
    def guarded(*args, **kwargs):
        with workload_lock():
            return fn(*args, **kwargs)
    return guarded
