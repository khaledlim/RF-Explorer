"""Loopback-only web server and isolated task management."""

import argparse
import json
import importlib.metadata
import os
import re
import secrets
import signal
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

BASE = Path(__file__).resolve().parent
ARTIFACTS = {"report.html", "robocop.log", "worker.log", "audit.json", "library-libdoc.html",
             "sbom-report.html", "sbom-report.xlsx", "sbom.cdx.json", "vulnerabilities.json"}
MEDIA_TYPES = {".html": "text/html", ".json": "application/json",
               ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
TARGET_KINDS = ("environment", "library", "search")
HISTORY_KINDS = ("audit", "sbom")


class TaskRequest(BaseModel):
    kind: str = "audit"
    source: str = "local"
    path: str = ""
    url: str = ""
    branch: str = ""
    options: List[str] = Field(default_factory=lambda: ["tests", "keywords", "technical_keywords", "variables", "docs", "executions"])
    language: str = "en"
    robocop: bool = True
    config_path: str = ""
    config_text: str = Field(default="", max_length=1_000_000)
    embed_artifacts: bool = False
    library: str = ""
    name: str = Field(default="", max_length=250)
    pattern: str = Field(default="", max_length=200)
    git_username: str = Field(default="", max_length=250)
    git_secret: str = Field(default="", max_length=1000)
    target: str = Field(default="", max_length=1000)
    vulnerabilities: bool = False


class Jobs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.lock = threading.RLock()
        self.items = {}
        self.secrets = {}
        self.processes = {}
        self.environment_cache = {}
        for path in self.root.glob("*/job.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                if item["status"] in ("queued", "running"):
                    item.update(status="failed", error="The server stopped before this task completed.")
                self.items[item["id"]] = item
            except (OSError, ValueError, KeyError):
                continue

    def _save(self, item):
        destination = self.root / item["id"] / "job.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(item, ensure_ascii=True), encoding="utf-8")
        temporary.replace(destination)

    def submit(self, payload):
        # Git secrets are kept in memory and passed to the worker by environment, never written to request.json.
        secret = payload.pop("git_secret", "")
        with self.lock:
            if payload.get("kind") == "environment":
                active = [item for item in self.items.values()
                          if item["kind"] == "environment" and item["status"] in ("queued", "running")
                          and item.get("target", "") == payload.get("target", "")]
                if active:
                    return dict(max(active, key=lambda item: item["created"]))
            if sum(item["status"] in ("queued", "running") for item in self.items.values()) >= 8:
                raise HTTPException(429, "Too many tasks. Wait for an existing task to finish.")
            identity = uuid.uuid4().hex
            directory = self.root / identity
            directory.mkdir()
            if payload["kind"] == "sbom":
                label = payload.get("library") or payload.get("target") or "Server Python environment"
            else:
                label = payload.get("name") or payload.get("pattern") or payload.get("url") or payload.get("path") or "Environment"
            item = {"id": identity, "kind": payload["kind"], "status": "queued", "created": datetime.now(timezone.utc).isoformat(),
                    "label": label}
            if payload["kind"] in TARGET_KINDS:
                item["target"] = payload.get("target", "")
            (directory / "request.json").write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
            if secret:
                self.secrets[identity] = secret
            self.items[identity] = item
            self._save(item)
            self.executor.submit(self._run, identity)
            return dict(item)

    def _run(self, identity):
        directory = self.root / identity
        secret = self.secrets.pop(identity, "")
        with self.lock:
            item = self.items[identity]
            if item["status"] != "queued":
                return
            environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            if secret:
                environment["RF_EXPLORER_GIT_SECRET"] = secret
            package_root = str(BASE.parents[1])
            environment["PYTHONPATH"] = package_root + os.pathsep + environment.get("PYTHONPATH", "")
            python = sys.executable
            if item.get("target"):
                from .interpreters import support_paths
                python = item["target"]
                # Server packages come after the target ones, so the target's Robot and libraries win.
                environment["RF_EXPLORER_SUPPORT_PATH"] = os.pathsep.join(support_paths())
            with (directory / "worker.log").open("w", encoding="utf-8") as log:
                try:
                    process = subprocess.Popen([python, "-m", "rf_explorer.web.worker", str(directory)], cwd=directory,
                                               stdout=log, stderr=subprocess.STDOUT, env=environment,
                                               start_new_session=os.name != "nt")
                except OSError as error:
                    item.update(status="failed", error=str(error))
                    self._save(item)
                    return
            self.processes[identity] = process
            item.update(status="running", started=datetime.now(timezone.utc).isoformat())
            self._save(item)
        try:
            process.wait(timeout=3600)
            result_file = directory / "result.json"
            result = json.loads(result_file.read_text(encoding="utf-8")) if result_file.exists() else {"ok": False, "error": "Worker stopped unexpectedly. Inspect the task log."}
            with self.lock:
                if item["status"] != "cancelled":
                    if result.get("ok"):
                        item.update(status="completed", data=result["data"])
                        if item["kind"] == "environment":
                            self.environment_cache[item.get("target", "")] = result["data"]
                    else:
                        item.update(status="failed", error=result.get("error", "Task failed."))
        except subprocess.TimeoutExpired:
            self.cancel(identity)
            with self.lock:
                item.update(status="failed", error="Task exceeded the one-hour time limit.")
        except (OSError, ValueError) as error:
            with self.lock:
                item.update(status="failed", error=str(error))
        finally:
            from .worker import cleanup_task_sources
            try:
                cleanup_task_sources(directory)
            except OSError as error:
                with self.lock:
                    item["cleanup_warning"] = str(error)
            with self.lock:
                self.processes.pop(identity, None)
                item["finished"] = datetime.now(timezone.utc).isoformat()
                self._save(item)

    def cancel(self, identity):
        with self.lock:
            item = self.items.get(identity)
            if not item:
                raise HTTPException(404, "Task not found.")
            process = self.processes.get(identity)
            if item["status"] not in ("queued", "running"):
                return dict(item)
            item["status"] = "cancelled"
            self._save(item)
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15)
            else:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            process.wait(timeout=15)
        return dict(item)

    def close(self):
        for identity, item in list(self.items.items()):
            if item["status"] in ("queued", "running"):
                self.cancel(identity)
        self.executor.shutdown(wait=True, cancel_futures=True)


def _target_interpreter(target):
    """Validated interpreter path, or an empty string for the server interpreter."""
    if not target or not target.strip():
        return ""
    from .interpreters import is_server, resolve_interpreter
    try:
        python = resolve_interpreter(target.strip())
    except ValueError as error:
        raise HTTPException(400, str(error))
    return "" if is_server(python) else str(python)


LOOPBACK_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]


def create_app(workspace=None, allowed_hosts=None):
    root =  Path(workspace) if workspace else Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "rf_explorer" / "web" / "jobs"
    jobs = Jobs(root)
    token = secrets.token_urlsafe(32)
    templates = Jinja2Templates(directory=str(BASE / "templates"))

    @asynccontextmanager
    async def lifespan(app):
        yield
        jobs.close()

    app = FastAPI(title="RF Explorer", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.jobs = jobs
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts or LOOPBACK_HOSTS))

    @app.middleware("http")
    async def local_session(request: Request, call_next):
        if request.url.path.startswith(("/api/", "/artifacts/")):
            supplied = request.headers.get("x-rf-token", "") if request.url.path.startswith("/api/") else request.cookies.get("rf_session", "")
            if not secrets.compare_digest(supplied, token):
                return JSONResponse({"detail": "Local application session required. Reload the application."}, status_code=403)
        if int(request.headers.get("content-length", "0")) > 1_100_000:
            return JSONResponse({"detail": "Request too large."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")

    @app.get("/")
    def home(request: Request):
        response = templates.TemplateResponse(request=request, name="index.html", context={"token": token, "assets_version": max(int(p.stat().st_mtime) for p in (BASE / "static").glob("app.*"))})
        response.set_cookie("rf_session", token, httponly=True, samesite="strict")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/tasks")
    def task_list():
        with jobs.lock:
            return [{key: value for key, value in item.items() if key != "data"} for item in sorted(jobs.items.values(), key=lambda item: item["created"], reverse=True)]

    @app.get("/api/environment/cache")
    def environment_cache(target: str = ""):
        with jobs.lock:
            active = [dict(item) for item in jobs.items.values()
                      if item["kind"] == "environment" and item["status"] in ("queued", "running")
                      and item.get("target", "") == target]
            task = max(active, key=lambda item: item["created"]) if active else None
            return {"data": jobs.environment_cache.get(target), "task": task}

    @app.get("/api/interpreters")
    def interpreter_list(refresh: bool = False):
        from .interpreters import detect
        return {"interpreters": detect(refresh)}

    @app.get("/api/interpreters/inspect")
    def interpreter_inspect(path: str):
        from .interpreters import describe
        try:
            return describe(path)
        except ValueError as error:
            raise HTTPException(400, str(error))

    @app.get("/api/history")
    def history(request: Request, kind: str = ""):
        kinds = (kind,) if kind in HISTORY_KINDS else HISTORY_KINDS
        with jobs.lock:
            recent = [dict(item) for item in sorted(jobs.items.values(), key=lambda item: item["created"], reverse=True) if item["kind"] in kinds][:25]
        return templates.TemplateResponse(request=request, name="history.html", context={"jobs": recent, "kind": kind})

    @app.post("/api/tasks", status_code=202)
    def new_task(payload: TaskRequest):
        if payload.kind not in ("audit", "environment", "library", "search", "sbom"):
            raise HTTPException(400, "Invalid task type.")
        if payload.kind == "audit":
            if payload.source not in ("local", "git") or payload.language not in ("en", "fr", "fi", "it", "nl", "pt-br", "pt-pt"):
                raise HTTPException(400, "Invalid audit options.")
            if not payload.options or set(payload.options) - {"tests", "keywords", "technical_keywords", "variables", "docs", "executions"}:
                raise HTTPException(400, "Select valid audit scopes.")
            if payload.source == "git":
                from .worker import validate_git_url
                try:
                    validate_git_url(payload.url)
                except ValueError as error:
                    raise HTTPException(400, str(error))
            elif not payload.path:
                raise HTTPException(400, "Choose a local project directory.")
        if payload.kind == "library" and (not payload.name.strip() or payload.language not in ("robot", "python")):
            raise HTTPException(400, "Choose a library and its language.")
        if payload.kind == "search" and not payload.pattern.strip():
            raise HTTPException(400, "Enter a keyword or regular expression.")
        if payload.kind == "sbom" and len(payload.library) > 250:
            raise HTTPException(400, "Library name is too long.")
        if payload.kind in TARGET_KINDS:
            payload.target = _target_interpreter(payload.target)
        return jobs.submit(payload.model_dump())

    @app.get("/api/tasks/{identity}")
    def task(identity: str):
        with jobs.lock:
            if identity not in jobs.items:
                raise HTTPException(404, "Task not found.")
            return dict(jobs.items[identity])

    @app.delete("/api/tasks/{identity}")
    def delete_task(identity: str):
        with jobs.lock:
            item = jobs.items.get(identity)
            if not item or item["kind"] not in HISTORY_KINDS:
                raise HTTPException(404, "Audit not found.")
            if item["status"] in ("queued", "running") or identity in jobs.processes:
                raise HTTPException(409, "Wait for the task to finish before deleting it.")
            try:
                shutil.rmtree(jobs.root / identity)
            except OSError as error:
                raise HTTPException(500, f"Could not delete the stored files: {error}")
            del jobs.items[identity]
        return {"id": identity, "deleted": True}

    @app.post("/api/tasks/{identity}/cancel")
    def cancel_task(identity: str):
        return jobs.cancel(identity)

    @app.get("/api/tasks/{identity}/log")
    def task_log(identity: str, raw: bool = False):
        if identity not in jobs.items:
            raise HTTPException(404, "Task not found.")
        path = jobs.root / identity / ("robocop.log" if raw else "worker.log")
        return {"text": path.read_text(encoding="utf-8", errors="replace")[-200000:] if path.exists() else ""}

    @app.get("/api/environment/packages/{package_name}")
    def environment_package(package_name: str, target: str = ""):
        target = _target_interpreter(target)
        if target:
            from .interpreters import package_details
            try:
                details = package_details(target, package_name)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                raise HTTPException(500, f"Package details could not be read: {error}")
            if details is None:
                raise HTTPException(404, "Package not found in this environment.")
            return details
        try:
            distribution = importlib.metadata.distribution(package_name)
        except importlib.metadata.PackageNotFoundError:
            raise HTTPException(404, "Package not found in this environment.")

        package_metadata = distribution.metadata
        normalize = lambda name: re.sub(r"[-_.]+", "-", name).lower()
        required_by = set()
        package_key = normalize(package_metadata.get("Name", package_name))
        for candidate in importlib.metadata.distributions():
            candidate_name = candidate.metadata.get("Name", "")
            if not candidate_name or normalize(candidate_name) == package_key:
                continue
            for requirement in candidate.metadata.get_all("Requires-Dist", []):
                match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
                if match and normalize(match.group(1)) == package_key:
                    required_by.add(candidate_name)
                    break

        top_level = distribution.read_text("top_level.txt") or ""
        return {
            "name": package_metadata.get("Name", package_name),
            "version": distribution.version,
            "summary": package_metadata.get("Summary", ""),
            "author": package_metadata.get("Author", ""),
            "author_email": package_metadata.get("Author-email", ""),
            "license": package_metadata.get("License-Expression") or package_metadata.get("License", ""),
            "homepage": package_metadata.get("Home-page", ""),
            "project_urls": package_metadata.get_all("Project-URL", []),
            "requires_python": package_metadata.get("Requires-Python", ""),
            "location": str(distribution.locate_file("")),
            "modules": sorted(line.strip() for line in top_level.splitlines() if line.strip()),
            "requires": package_metadata.get_all("Requires-Dist", []),
            "required_by": sorted(required_by, key=str.casefold),
            "installer": (distribution.read_text("INSTALLER") or "").strip(),
        }

    @app.get("/api/directories")
    def directories(path: Optional[str] = None):
        directory = Path(path).expanduser().resolve() if path else Path.home()
        if not directory.is_dir():
            raise HTTPException(400, "Directory not found.")
        try:
            children = sorted([item for item in directory.iterdir() if item.is_dir() and not item.name.startswith(".")], key=lambda item: item.name.casefold())
        except OSError:
            raise HTTPException(403, "This directory cannot be read.")
        return {"path": str(directory), "parent": str(directory.parent),
                "children": [item.name for item in children],
                "child_paths": [str(item.resolve()) for item in children]}

    @app.get("/robot-preview")
    def robot_preview():
        return FileResponse(BASE / "templates" / "robot-preview.html", media_type="text/html", headers={
            "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; "
            "script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data:; frame-src data: blob:",
        })

    @app.get("/artifacts/{identity}/{name}")
    def artifact(identity: str, name: str, download: bool = False):
        if identity not in jobs.items or name not in ARTIFACTS:
            raise HTTPException(404, "Artifact not found.")
        path = jobs.root / identity / name
        if not path.is_file():
            raise HTTPException(404, "Artifact is not ready.")
        filename = name
        if name == "library-libdoc.html" and download:
            libdoc_name = jobs.items[identity].get("data", {}).get("libdoc_filename", "")
            if Path(libdoc_name).name == libdoc_name and libdoc_name.endswith(".html"):
                filename = libdoc_name
        response = FileResponse(path, filename=filename, content_disposition_type="attachment" if download else "inline",
                                media_type=MEDIA_TYPES.get(Path(name).suffix, "text/plain"))
        if name.endswith(".html"):
            script_policy = " 'unsafe-eval'" if name == "library-libdoc.html" else ""
            frame_policy = " 'self'" if name == "report.html" and jobs.items[identity]["kind"] == "audit" else ""
            response.headers["Content-Security-Policy"] = f"sandbox allow-scripts; default-src 'self' data: blob: 'unsafe-inline'{script_policy}; frame-src data: blob:{frame_policy}; connect-src 'none'"
        return response

    return app


def _console_colors():
    """Enable ANSI colors in Windows consoles (cmd); disable them when impossible."""
    if os.name != "nt":
        return None
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)
    mode = ctypes.c_uint32()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(mode.value & 0x0004) or bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))


def main(argv=None):
    import socket
    import uvicorn
    from .service import clear_state, write_state
    parser = argparse.ArgumentParser(description="Start RF Explorer's local web application")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1", help="Interface to listen on (default: loopback only; use 0.0.0.0 for a network server)")
    parser.add_argument("--allowed-host", action="append", dest="allowed_hosts", metavar="NAME",
                        help="Host name accepted in requests (repeatable, '*' accepts any). Defaults to '*' when --host is not loopback.")
    parser.add_argument("--logs", action="store_true", help="Print HTTP request logs")
    args = parser.parse_args(argv)
    port = args.port
    if not 1 <= port <= 65535:
        parser.error("Port must be between 1 and 65535")
    loopback = args.host in ("127.0.0.1", "localhost", "::1")
    allowed_hosts = args.allowed_hosts or (LOOPBACK_HOSTS if loopback else ["*"])
    with socket.socket() as probe:
        try:
            probe.bind((args.host, port))
        except OSError:
            probe.bind((args.host, 0))
            port = probe.getsockname()[1]
    display_host = socket.gethostname() if args.host in ("0.0.0.0", "::") else args.host
    print(f"RF Explorer Web: http://{display_host}:{port}", flush=True)
    write_state(port, args.logs, args.host)
    try:
        uvicorn.run(create_app(allowed_hosts=allowed_hosts), host=args.host, port=port, use_colors=_console_colors(),
                    log_level="info", access_log=args.logs)
    finally:
        clear_state()


if __name__ == "__main__":
    main()