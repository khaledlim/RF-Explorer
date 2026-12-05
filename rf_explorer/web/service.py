"""Lifecycle of the local web server: start, stop and status."""

import argparse
import importlib.util
import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

from rich.console import Console

console = Console()

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "rf_explorer" / "web"
STATE_FILE = DATA_DIR / "server.json"
RUNNING = "[bold green]● running[/bold green]"
STOPPED = "[bold red]● stopped[/bold red]"


def write_state(port, logs, host="127.0.0.1"):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port, "url": f"http://127.0.0.1:{port}",
                                      "host": host, "logs": logs}), encoding="utf-8")


def _mark_stopped(state):
    STATE_FILE.write_text(json.dumps(dict(state, stopped=True)), encoding="utf-8")


def clear_state():
    state = read_state()
    if state and state.get("pid") == os.getpid():
        _mark_stopped(state)


def read_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _responds(port, host="127.0.0.1"):
    # Bypass system proxies. Wildcard binds are reached through loopback.
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{probe_host}:{port}/", timeout=2) as response:
            return response.status == 200 and b"RF Explorer" in response.read(4096)
    except OSError:
        return False


def running_state():
    state = read_state()
    if (state and not state.get("stopped") and isinstance(state.get("port"), int)
            and isinstance(state.get("pid"), int) and _responds(state["port"], state.get("host", "127.0.0.1"))):
        return state
    return None


def _show_running(state):
    console.print(f"{RUNNING}  {state['url']}  (PID {state['pid']})")


def _show_stopped():
    state = read_state()
    if state and isinstance(state.get("pid"), int):
        console.print(f"{STOPPED}  RF Explorer stopped (PID {state['pid']}).")
    else:
        console.print(f"{STOPPED}  RF Explorer is not running.")


def status(argv=None):
    argparse.ArgumentParser(prog="rf-explorer status", description="Show whether the RF Explorer web server is running").parse_args(argv)
    state = running_state()
    if state:
        _show_running(state)
        return 0
    _show_stopped()
    return 3


def start(argv=None):
    parser = argparse.ArgumentParser(prog="rf-explorer start", description="Start the RF Explorer web server (Ctrl+C or rf-explorer stop to quit)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1", help="Interface to listen on (0.0.0.0 for network access)")
    parser.add_argument("--allowed-host", action="append", dest="allowed_hosts", metavar="NAME",
                        help="Host name accepted in requests (repeatable, '*' accepts any)")
    parser.add_argument("--logs", action="store_true", help="Also print HTTP request logs (GET, POST, ...)")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    state = running_state()
    if state:
        console.print("RF Explorer is already running.")
        _show_running(state)
        return 0
    if importlib.util.find_spec("fastapi") is None or importlib.util.find_spec("uvicorn") is None:
        console.print('[red]Web dependencies are missing. Run: pip install "lib-explorer[web]"[/red]')
        return 1
    from .app import main
    extra = []
    if args.host != "127.0.0.1":
        extra += ["--host", args.host]
    for name in args.allowed_hosts or []:
        extra += ["--allowed-host", name]
    main(["--port", str(args.port)] + extra + (["--logs"] if args.logs else []))
    return 0


def stop(argv=None):
    argparse.ArgumentParser(prog="rf-explorer stop", description="Stop the RF Explorer web server").parse_args(argv)
    state = running_state()
    if not state:
        _show_stopped()
        return 0
    pid = state["pid"]
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
    else:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and _responds(state["port"], state.get("host", "127.0.0.1")):
        time.sleep(0.3)
    _mark_stopped(state)
    console.print(f"{STOPPED}  RF Explorer stopped (PID {pid}).")
    return 0
