"""Discovery and validation of Python interpreters that RF Explorer can inspect."""

import json
import logging
import os
import re
import site
import subprocess
import sys
import sysconfig
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_PROBE = (
    "import json, sys\n"
    "from importlib import metadata\n"
    "try:\n    robot = metadata.version('robotframework')\n"
    "except Exception:\n    robot = None\n"
    "print(json.dumps({'python_version': sys.version.split()[0], 'robot_version': robot}))\n"
)

_PACKAGE_DETAILS = r'''
import json, re, sys
from importlib import metadata
name = sys.argv[1]
try:
    distribution = metadata.distribution(name)
except metadata.PackageNotFoundError:
    sys.exit(3)
meta = distribution.metadata
normalize = lambda value: re.sub(r"[-_.]+", "-", value).lower()
key = normalize(meta.get("Name", name))
required_by = set()
for candidate in metadata.distributions():
    candidate_name = candidate.metadata.get("Name", "")
    if not candidate_name or normalize(candidate_name) == key:
        continue
    for requirement in candidate.metadata.get_all("Requires-Dist") or []:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
        if match and normalize(match.group(1)) == key:
            required_by.add(candidate_name)
            break
top_level = distribution.read_text("top_level.txt") or ""
print(json.dumps({
    "name": meta.get("Name", name), "version": distribution.version, "summary": meta.get("Summary", ""),
    "author": meta.get("Author", ""), "author_email": meta.get("Author-email", ""),
    "license": meta.get("License-Expression") or meta.get("License", ""), "homepage": meta.get("Home-page", ""),
    "project_urls": meta.get_all("Project-URL") or [], "requires_python": meta.get("Requires-Python", ""),
    "location": str(distribution.locate_file("")),
    "modules": sorted(line.strip() for line in top_level.splitlines() if line.strip()),
    "requires": meta.get_all("Requires-Dist") or [], "required_by": sorted(required_by, key=str.casefold),
    "installer": (distribution.read_text("INSTALLER") or "").strip(),
}))
'''

_cache = None
_lock = threading.Lock()
_logger = logging.getLogger(__name__)


def _key(path):
    return os.path.normcase(os.path.realpath(str(path)))


def _interpreter_key(python):
    root = _venv_root(python)
    return (_key(root) if root is not None else None, _key(python))


def _invocation_path(python):
    # Resolving bin/python itself would launch the base Python outside the venv.
    return Path(os.path.abspath(python)) if _venv_root(python) is not None else Path(python).resolve()


def _executable(folder):
    folder = Path(folder)
    for candidate in (folder / "Scripts" / "python.exe", folder / "bin" / "python", folder / "bin" / "python3",
                      folder / "python.exe"):
        if candidate.is_file():
            return candidate
    return None


def resolve_interpreter(target):
    """Return the Python executable for a venv/conda folder or an interpreter path."""
    path = Path(str(target)).expanduser()
    if path.is_dir():
        path = _executable(path) or path
    # The interpreter is executed by RF Explorer, so only accept Python executables.
    if not path.is_file() or not path.name.casefold().startswith("python"):
        raise ValueError("Choose a virtual environment folder, a conda environment or a Python interpreter.")
    return _invocation_path(path)


def is_server(path):
    return _interpreter_key(path) == _interpreter_key(sys.executable)


def environment_root(python):
    python = Path(python)
    return python.parent.parent if python.parent.name.casefold() in ("scripts", "bin") else python.parent


def _venv_root(python):
    root = environment_root(python)
    return root if (root / "pyvenv.cfg").is_file() else None


def _kind(python, default):
    root = environment_root(python)
    if (root / "conda-meta").is_dir():
        return "conda"
    if (root / "pyvenv.cfg").is_file():
        return "venv"
    return default


def _name(python, kind):
    root = environment_root(python)
    if kind == "conda" and not (root.parent.name.casefold() == "envs"):
        return "base"
    if kind == "global":
        return "Global"
    return root.name or str(root)


def _conda_candidates():
    roots = []
    if os.environ.get("CONDA_EXE"):
        roots.append(Path(os.environ["CONDA_EXE"]).parent.parent)
    for prefix in (sys.prefix, sys.base_prefix):
        prefix = Path(prefix)
        if (prefix / "conda-meta").is_dir():
            roots.append(prefix.parent.parent if prefix.parent.name.casefold() == "envs" else prefix)
    folders = list(roots)
    for root in roots:
        envs = root / "envs"
        if envs.is_dir():
            folders.extend(child for child in envs.iterdir() if child.is_dir())
    environments = Path.home() / ".conda" / "environments.txt"
    try:
        folders.extend(Path(line.strip()) for line in environments.read_text(encoding="utf-8").splitlines() if line.strip())
    except OSError:
        pass
    return [(folder, "conda") for folder in folders]


def _venv_home_candidates():
    homes = [Path.home() / ".virtualenvs", Path.home() / ".local" / "share" / "virtualenvs",
             Path.home() / ".cache" / "pypoetry" / "virtualenvs",
             Path.home() / "Library" / "Caches" / "pypoetry" / "virtualenvs"]
    if os.environ.get("WORKON_HOME"):
        homes.append(Path(os.environ["WORKON_HOME"]).expanduser())
    if os.environ.get("LOCALAPPDATA"):
        homes.append(Path(os.environ["LOCALAPPDATA"]) / "pypoetry" / "Cache" / "virtualenvs")
    folders = []
    for home in homes:
        if home.is_dir():
            folders.extend(child for child in home.iterdir() if child.is_dir())
    return [(folder, "venv") for folder in folders]


def _local_venv_candidates(root=None):
    configured = []
    if root is not None:
        roots = [Path(root)]
    elif os.name == "nt":
        roots = [Path(os.environ.get("SystemDrive", "C:") + os.sep)]
    else:
        roots = [Path.home(), Path("/opt"), Path("/workspace"), Path("/workspaces"), Path("/srv")]

    if root is None:
        for value in os.environ.get("RF_EXPLORER_INTERPRETER_ROOTS", "").split(os.pathsep):
            if not value:
                continue
            try:
                folder = Path(value).expanduser()
                if folder.is_absolute() and folder.is_dir():
                    configured.append(folder)
                    continue
            except (OSError, RuntimeError) as error:
                _logger.warning("Cannot use interpreter search folder %r: %s", value, error)
                continue
            _logger.warning("Interpreter search folder must be an existing absolute directory: %r", value)
        unique_roots = {}
        for folder in configured:
            unique_roots.setdefault(_key(folder), folder)
        configured = list(unique_roots.values())
        roots = [folder for folder in roots if _key(folder) not in unique_roots]

    excluded = {"$recycle.bin", "system volume information", "windows", "windows.old", "program files",
                "program files (x86)", "programdata", "recovery", "config.msi", ".git", "node_modules",
                "site-packages", "__pycache__", ".cache", "proc", "sys", "dev", "run", "usr", "var",
                "lib", "lib64", "bin", "sbin", "etc", "boot", "applications", "volumes", "mnt", "media"}
    priority = {"zrbf": 0, "stacks": 1, "runtimes": 2, "envs": 3, "venvs": 3, "venv": 3,
                ".venv": 3, "users": 4, "projects": 4}
    folders = []
    shallow = deque((folder, 0) for folder in configured)
    deferred = []
    pending = [(folder, 0) for folder in reversed(roots) if folder.is_dir()]
    started = time.monotonic()
    visited = 0
    while (shallow or deferred or pending) and visited < 12000 and len(folders) < 100 and time.monotonic() - started < 1.5:
        checking_shallow = bool(shallow)
        if checking_shallow:
            folder, depth = shallow.popleft()
        else:
            if deferred:
                pending.extend(reversed(deferred))
                deferred.clear()
            folder, depth = pending.pop()
        visited += 1
        try:
            if (folder / "pyvenv.cfg").is_file():
                folders.append((folder, "venv"))
                continue
            if (folder / "conda-meta").is_dir():
                folders.append((folder, "conda"))
                continue
            if checking_shallow and depth == 1:
                # Check sibling environments before enumerating any deeper directories.
                deferred.append((folder, depth))
                continue
            if depth >= 8:
                continue
            children = []
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name.casefold() in excluded:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            children.append(Path(entry.path))
                    except OSError:
                        continue
            children.sort(key=lambda child: (priority.get(child.name.casefold(), 5), child.name.casefold()))
            if checking_shallow:
                shallow.extend((child, depth + 1) for child in children)
            else:
                pending.extend((child, depth + 1) for child in reversed(children))
        except OSError:
            continue
    return folders


def _pyenv_candidates():
    folders = []
    for versions in (Path.home() / ".pyenv" / "versions", Path.home() / ".pyenv" / "pyenv-win" / "versions"):
        if versions.is_dir():
            folders.extend(child for child in versions.iterdir() if child.is_dir())
    return [(folder, "pyenv") for folder in folders]


def _launcher_candidates():
    if os.name != "nt":
        return []
    try:
        output = subprocess.run(["py", "-0p"], capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    paths = (re.search(r"(?:[A-Za-z]:\\|\\\\).*python[w]?\.exe", line, re.IGNORECASE) for line in output.splitlines())
    return [(Path(match.group(0).strip()), "global") for match in paths if match]


def _path_candidates():
    names = ("python.exe",) if sys.platform == "win32" else ("python3", "python")
    found = []
    directories = os.environ.get("PATH", "").split(os.pathsep)
    if sys.platform == "darwin":
        directories.extend(("/opt/homebrew/bin", "/usr/local/bin"))
    for directory in dict.fromkeys(directories):
        # Skip the Microsoft Store aliases, which only open the Store.
        if not directory or "windowsapps" in directory.casefold():
            continue
        for name in names:
            candidate = Path(directory) / name
            if candidate.is_file():
                found.append((candidate, "global"))
    return found


def _describe(python, kind):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    try:
        process = subprocess.run([str(python), "-E", "-c", _PROBE], capture_output=True, text=True,
                                 timeout=15, env=environment, check=False)
        details = json.loads(process.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None
    server = is_server(python)
    environment_kind = _kind(python, kind)
    return {"path": str(python), "name": _name(python, environment_kind),
            "kind": "server" if server else environment_kind, "server": server,
            "python_version": details.get("python_version", ""), "robot_version": details.get("robot_version")}


def describe(target):
    """Validate and describe one interpreter chosen by the user."""
    python = resolve_interpreter(target)
    details = _describe(python, "custom")
    if details is None:
        raise ValueError(f"The interpreter could not be started: {python}")
    return details


def detect(refresh=False):
    """Interpreters found in standard locations, the server interpreter first."""
    global _cache
    with _lock:
        if _cache is not None and not refresh:
            return list(_cache)
        candidates = [(Path(sys.executable), "server")]
        for source in (_conda_candidates, _pyenv_candidates, _venv_home_candidates, _local_venv_candidates,
                   _launcher_candidates, _path_candidates):
            try:
                candidates.extend(source())
            except OSError:
                continue
        unique = {}
        for location, kind in candidates:
            python = _executable(location) if Path(location).is_dir() else Path(location)
            if python and python.is_file() and python.name.casefold().startswith("python"):
                unique.setdefault(_interpreter_key(python), (_invocation_path(python), kind))
        with ThreadPoolExecutor(max_workers=8) as executor:
            described = list(executor.map(lambda item: _describe(*item), unique.values()))
        found = [item for item in described if item]
        _cache = sorted(found, key=lambda item: (not item["server"], item["kind"] == "global", item["name"].casefold()))
        return list(_cache)


def support_paths():
    """Server site-packages providing RF Explorer dependencies to a target interpreter."""
    paths = [sysconfig.get_paths().get("purelib"), sysconfig.get_paths().get("platlib")]
    try:
        paths.append(site.getusersitepackages())
    except AttributeError:
        pass
    return [path for path in dict.fromkeys(paths) if path and os.path.isdir(path)]


def package_details(python, name):
    """Package metadata read with the interpreter that owns the package."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    process = subprocess.run([str(python), "-E", "-c", _PACKAGE_DETAILS, name], capture_output=True, text=True,
                             timeout=60, env=environment, check=False)
    if process.returncode == 3:
        return None
    if process.returncode:
        raise ValueError(process.stderr.strip()[-500:] or "Package details could not be read.")
    return json.loads(process.stdout)
