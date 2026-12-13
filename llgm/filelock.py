"""A non-blocking lock on an open file (opened "a+b"), released by the OS if the process dies.

Windows uses msvcrt.locking on the file's first byte; everything else uses fcntl.flock. Both refuse a second
handle to the same file, even in the same process.
"""
try:
    import msvcrt
except ImportError:  # not Windows
    msvcrt = None
    import fcntl


def try_lock(f):
    """True if this handle now holds the lock; False if another holds it."""
    try:
        if msvcrt:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def unlock(f):
    try:
        if msvcrt:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
