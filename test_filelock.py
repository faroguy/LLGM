"""The portable file lock: one holder at a time, on Windows and elsewhere."""
import os
import shutil
import sys
import tempfile

from llgm import filelock, roster

ok = True


def check(label, cond):
    global ok
    ok &= bool(cond)
    print(("[ok]   " if cond else "[FAIL] ") + label)


TMP = tempfile.mkdtemp()
try:
    p = os.path.join(TMP, "x.lock")
    with open(p, "a+b") as a, open(p, "a+b") as b:
        check("the first handle gets the lock", filelock.try_lock(a))
        check("a second handle is refused while it's held", not filelock.try_lock(b))
        filelock.unlock(a)
        check("...and gets it once it's released", filelock.try_lock(b))
        filelock.unlock(b)
    with roster.locked(TMP, "game"):
        with open(roster.path(TMP, "game") + ".lock", "a+b") as other:
            check("roster.locked holds the roster's lock", not filelock.try_lock(other))
    with open(roster.path(TMP, "game") + ".lock", "a+b") as other:
        check("...and lets go afterwards", filelock.try_lock(other))
        filelock.unlock(other)
    roster.save(TMP, "game", "console", {"name": "Wren"})
    check("a saved character is read back", roster.of(TMP, "game", "console") == {"Wren": {"name": "Wren"}})
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
sys.exit(0 if ok else 1)
