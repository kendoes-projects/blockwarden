"""Starts Blockwarden's helper or web panel on Windows (run by the two Task Scheduler tasks).

    pythonw.exe launcher.py <settings.json> helper|web

It loads the settings into the environment, sends all output to a log file (pythonw has no console),
then runs the helper (helper/helper.py) or the web panel (uvicorn app.hub:app).
"""
import json
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_LOG = 5 * 1024 * 1024


def open_log(folder: Path, name: str):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.log"
    try:
        if path.stat().st_size > MAX_LOG:
            os.replace(path, path.with_suffix(".log.1"))
    except OSError:
        pass
    return open(path, "a", buffering=1, encoding="utf-8", errors="replace")  # noqa: SIM115 - stays open for the whole run


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in ("helper", "web"):
        sys.exit("usage: launcher.py <settings.json> helper|web")
    settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    for key, value in settings.items():
        os.environ[str(key)] = str(value)
    log = open_log(Path(os.environ.get("LOG_DIR") or HERE / "logs"), sys.argv[2])
    sys.stdout = sys.stderr = log
    os.chdir(HERE)
    if sys.argv[2] == "helper":
        sys.argv = [str(HERE / "helper" / "helper.py")]
        runpy.run_path(sys.argv[0], run_name="__main__")
        return
    sys.path.insert(0, str(HERE))
    import uvicorn
    uvicorn.run("app.hub:app", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8787")),  # noqa: S104 - reachable on the home network by design
                server_header=False, log_level=os.environ.get("LOG_LEVEL", "info").lower())


if __name__ == "__main__":
    main()
