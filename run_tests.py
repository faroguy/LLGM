"""Run every test_*.py (or the names given) and summarise.

A suite passes when it exits 0 and prints "ALL PASS".
Usage: python run_tests.py [test_x.py ...]
"""
import glob
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    names = sys.argv[1:] or sorted(glob.glob(os.path.join(HERE, "test_*.py")))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    failed = []
    for path in names:
        name = os.path.basename(path)
        start = time.time()
        try:
            proc = subprocess.run([sys.executable, os.path.join(HERE, name)], cwd=HERE, env=env,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=600)
            out = proc.stdout + proc.stderr
            # Demo scripts (no checks) pass if they exit cleanly.
            demo = "ALL PASS" not in out and "SOME CHECKS FAILED" not in out
            good = proc.returncode == 0 and "SOME CHECKS FAILED" not in out
        except subprocess.TimeoutExpired:
            out, good, demo = "TIMEOUT after 600s", False, False
        label = ("RAN " if demo else "PASS") if good else "FAIL"
        print(f"{label}  {name}  ({time.time() - start:.0f}s)", flush=True)
        if not good:
            failed.append(name)
            lines = [l for l in out.splitlines() if l.strip()]
            bad = [l for l in lines if "FAIL" in l or "Error" in l or "Traceback" in l]
            for line in (bad[:15] or lines[-15:]):
                print("      " + line[:200])
    print(f"\n{len(names) - len(failed)}/{len(names)} suites pass"
          + (": failed " + ", ".join(failed) if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
