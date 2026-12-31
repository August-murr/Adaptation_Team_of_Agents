"""Exclusive ownership of a worker workspace across starts and recovery."""
import fcntl
from contextlib import contextmanager


@contextmanager
def worker_lock(root):
    with (root/'worker.lock').open('a') as owner:
        try:fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Worker workspace is already owned') from None
        try:yield
        finally:fcntl.flock(owner,fcntl.LOCK_UN)
