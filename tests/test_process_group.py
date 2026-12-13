"""`pdf2epub dev` runs vite under npm: stopping it must stop the whole process tree, on every OS (#32)."""

import os
import subprocess
import sys
import time

from pdf2epub.cli import _group_popen_kwargs, _stop_group

# A parent that starts a long-running child (like npm starting vite) and prints the child's pid.
PARENT = (
    "import subprocess, sys, time;"
    "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
    "print(c.pid, flush=True);"
    "time.sleep(60)"
)


def alive(pid: int) -> bool:
    if sys.platform == "win32":  # os.kill(pid, 0) would terminate the process on Windows
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
        return str(pid) in out.split()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # an exited child of ours that nobody reaped yet still has a pid: count zombies as gone
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def wait_gone(pid: int, timeout: float = 10) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_stop_group_stops_the_whole_tree():
    proc = subprocess.Popen(
        [sys.executable, "-c", PARENT],
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_group_popen_kwargs(),
    )
    child = int(proc.stdout.readline())
    assert alive(child)

    _stop_group(proc)

    assert proc.poll() is not None
    assert wait_gone(child), "the grandchild (vite) outlived the stop"


def test_stop_group_after_exit_is_quiet():
    proc = subprocess.Popen([sys.executable, "-c", "pass"], **_group_popen_kwargs())
    proc.wait()
    _stop_group(proc)  # the server already stopped by itself: nothing to do, no error
