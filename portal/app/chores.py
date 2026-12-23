"""Slow background work, each job in its own low-priority process: pages stay quick while it runs, and its memory is freed after.

    python -m app.chores items|lag|map [force]
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

PORTAL_DIR = Path(__file__).resolve().parent.parent


def start(name, state, force=False):
    """Start a job and keep copying its progress into `state`. Returns at once."""
    state.update(running=True, error=None, progress=0)

    def follow():
        try:
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with subprocess.Popen([sys.executable, "-m", "app.chores", name, *(["force"] if force else [])], cwd=PORTAL_DIR,
                                  stdout=subprocess.PIPE, creationflags=flags) as p:
                for line in p.stdout:
                    state.update(json.loads(line))
            if p.returncode:
                state["error"] = f"stopped early (exit {p.returncode})"
        except (OSError, ValueError) as exc:
            state["error"] = str(exc)
        finally:
            state["running"] = False
    threading.Thread(target=follow, daemon=True, name=f"chore-{name}").start()


def main(name, *args):
    if os.name != "nt":
        os.nice(15)
    from . import items, lag, mapgen
    job, state = {"items": (items.build, items._state), "lag": (lag.scan, lag._state), "map": (mapgen.draw_changed, {})}[name]
    t = threading.Thread(target=job, args=("force",) if "force" in args else (), daemon=True)
    t.start()
    while t.is_alive():
        t.join(1)
        print(json.dumps(state), flush=True)   # fails, and so ends this process, once the panel is gone


if __name__ == "__main__":
    main(*sys.argv[1:])
