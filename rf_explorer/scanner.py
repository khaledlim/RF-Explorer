"""
scanner.py
Scan installed Python modules and Robot Framework libraries.
"""
import pkgutil
import os, sys
import contextlib
import json
import time
import hashlib
import ast
import importlib.util
import importlib.machinery
from pathlib import Path
import site
import sysconfig
from rich.console import Console
from rich.table import Table
from rf_explorer.utils import (
    list_rpa_libraries,
    build_libdoc_spec_with_dummies,
    build_libdoc_spec_with_safe_defaults,
)

console = Console()

CACHE_VERSION = 4
DEFAULT_SCAN_CACHE_TTL = 300
CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "rf_explorer"
CACHE_PATH = CACHE_DIR / "scan_cache.json"
# Restricts discovery to another interpreter's import paths (web worker); None means sys.path.
MODULE_PATHS = None

ROBOT_BUILTIN_LIBRARIES = {
    "BuiltIn",
    "Collections",
    "DateTime",
    "Dialogs",
    "OperatingSystem",
    "Process",
    "Screenshot",
    "String",
    "Telnet",
    "XML",
}

# Optional -> If Robot Framework is installed
try:
    from robot.libdoc import LibraryDocumentation
except ImportError:
    LibraryDocumentation = None

try:
    from robot.output.logger import LOGGER as _ROBOT_LOGGER
except ImportError:
    _ROBOT_LOGGER = None


# ======================================================
# HELPERS
# ======================================================

@contextlib.contextmanager
def suppress_output():
    sys.stdout.flush()
    sys.stderr.flush()
    redirect_descriptors = os.name != "nt"
    stdout_fd = os.dup(1) if redirect_descriptors else None
    stderr_fd = os.dup(2) if redirect_descriptors else None
    robot_console = None
    robot_message_cache = None
    robot_error_occurred = None
    robot_auto_console = None
    # Robot 7.5 exposes _console as a read-only property backed by a private attribute.
    console_attribute = ("_Logger__console" if _ROBOT_LOGGER is not None
                         and isinstance(getattr(type(_ROBOT_LOGGER), "_console", None), property) else "_console")
    if _ROBOT_LOGGER is not None:
        robot_console = getattr(_ROBOT_LOGGER, console_attribute, None)
        robot_message_cache = getattr(_ROBOT_LOGGER, "_message_cache", None)
        robot_error_occurred = getattr(_ROBOT_LOGGER, "_error_occurred", None)
        robot_auto_console = getattr(_ROBOT_LOGGER, "_auto_register_console_logger", None)
        _ROBOT_LOGGER.unregister_console_logger()
        _ROBOT_LOGGER._message_cache = None
    try:
        with open(os.devnull, "w") as null_stream:
            try:
                if redirect_descriptors:
                    os.dup2(null_stream.fileno(), 1)
                    os.dup2(null_stream.fileno(), 2)
                with contextlib.redirect_stdout(null_stream), contextlib.redirect_stderr(null_stream):
                    yield
            finally:
                if redirect_descriptors:
                    os.dup2(stdout_fd, 1)
                    os.dup2(stderr_fd, 2)
    finally:
        if _ROBOT_LOGGER is not None:
            setattr(_ROBOT_LOGGER, console_attribute, robot_console)
            if robot_auto_console is not None:
                _ROBOT_LOGGER._auto_register_console_logger = robot_auto_console
            _ROBOT_LOGGER._message_cache = robot_message_cache
            if robot_error_occurred is not None:
                _ROBOT_LOGGER._error_occurred = robot_error_occurred
        if redirect_descriptors:
            os.close(stdout_fd)
            os.close(stderr_fd)


def is_internal(name):
    return name.startswith("_") or "__" in name


def classify(name):
    lname = name.lower()

    # Robot built-in libraries
    if name in ROBOT_BUILTIN_LIBRARIES:
        return "robot"

    if "py" in lname:
        return "python"

    # Explicit Robot naming conventions
    if lname.startswith("rpa"):
        return "robot"
    if lname.endswith("library"):
        return "robot"
    if "robotframework" in lname:
        return "robot"

    if name and name[0].isupper() and any(c.islower() for c in name):
        return "robot"

    return "python"


def probe_robot_keywords(lib_name):

    if LibraryDocumentation is None:
        return False, 0
    try:
        with suppress_output():
            doc = LibraryDocumentation(lib_name)
            keyword_count = len(doc.keywords)
        return True, keyword_count
    except Exception:
        # Keep fallback lightweight: no distribution-name probing during scan.
        specs = []
        dummy_spec = build_libdoc_spec_with_dummies(lib_name)
        safe_spec = build_libdoc_spec_with_safe_defaults(lib_name)

        if dummy_spec:
            specs.append(dummy_spec)
        if safe_spec and safe_spec not in specs:
            specs.append(safe_spec)

        for spec in specs:
            try:
                with suppress_output():
                    doc = LibraryDocumentation(spec)
                    keyword_count = len(doc.keywords)
                return True, keyword_count
            except Exception:
                continue

        return False, 0


def probe_python_functions(module_name):
    """Return public function/class/method count via static AST parsing."""
    try:
        spec = importlib.util.find_spec(module_name)
    except Exception:
        return 0

    if spec is None:
        return 0

    def count_defs_in_file(path):
        if not path.exists() or not path.is_file() or path.suffix != ".py":
            return 0

        try:
            source = path.read_text(encoding="utf-8")
        except Exception:
            return 0

        try:
            tree = ast.parse(source)
        except Exception:
            return 0

        count = 0
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                count += 1

        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or node.name.startswith("_"):
                continue

            count += 1
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and not method.name.startswith("_"):
                    count += 1

        return count

    files_to_parse = []

    # Package mode: include __init__.py + direct child modules for a more intuitive count.
    search_locations = getattr(spec, "submodule_search_locations", None)
    if search_locations:
        root = Path(next(iter(search_locations)))
        init_file = root / "__init__.py"
        if init_file.exists():
            files_to_parse.append(init_file)

        try:
            child_files = sorted(
                p for p in root.glob("*.py")
                if p.name != "__init__.py" and not p.name.startswith("_")
            )
            files_to_parse.extend(child_files[:30])
        except Exception:
            pass
    else:
        source_path = getattr(spec, "origin", None)
        if source_path and source_path not in ("built-in", "frozen"):
            files_to_parse.append(Path(source_path))
        else:
            # Fallback for frozen modules when stdlib source file exists (e.g. os.py).
            stdlib = Path(sysconfig.get_paths().get("stdlib", ""))
            if stdlib:
                mod_file = stdlib / f"{module_name.replace('.', os.sep)}.py"
                pkg_init = stdlib / module_name.replace(".", os.sep) / "__init__.py"
                if mod_file.exists():
                    files_to_parse.append(mod_file)
                elif pkg_init.exists():
                    files_to_parse.append(pkg_init)

    if not files_to_parse:
        return 0

    return sum(count_defs_in_file(path) for path in files_to_parse)


def _distribution_fingerprint():
    """Build a deterministic fingerprint of the active Python environment."""
    markers = _site_package_markers()

    payload = "\n".join([
        os.path.realpath(sys.executable),
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        *markers,
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _site_package_markers():
    """Return normalized package markers from site-packages directories."""
    site_dirs = []

    try:
        site_dirs.extend(site.getsitepackages())
    except Exception:
        pass

    try:
        user_site = site.getusersitepackages()
        if user_site:
            site_dirs.append(user_site)
    except Exception:
        pass

    purelib = sysconfig.get_paths().get("purelib")
    if purelib:
        site_dirs.append(purelib)

    seen = set()
    normalized_dirs = []
    for path in site_dirs:
        if not path:
            continue
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        normalized_dirs.append(real)

    markers = []
    for folder in sorted(normalized_dirs):
        p = Path(folder)
        if not p.exists():
            continue
        for pattern in ("*.dist-info", "*.egg-info"):
            for item in p.glob(pattern):
                markers.append(item.name.lower())

    return sorted(set(markers))


def _installed_packages_snapshot():
    """Return package-level snapshot used to invalidate cache automatically."""
    markers = _site_package_markers()
    joined = "\n".join(markers)
    return len(markers), hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _discover_modules():
    """Return a sorted unique list of visible modules for scan classification."""
    modules = sorted([name for _, name, _ in pkgutil.iter_modules(MODULE_PATHS)])
    if MODULE_PATHS is None or importlib.machinery.PathFinder.find_spec("RPA", MODULE_PATHS):
        modules.extend(list_rpa_libraries())
    return sorted(set(modules))


def _modules_snapshot(modules):
    """Return lightweight integrity snapshot for module discovery state."""
    joined = "\n".join(modules)
    return len(modules), hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _serialize_scan_result(result):
    return {
        "robot": [[name, kw] for name, kw in result.get("robot", [])],
        "python": [[name, fn_count] for name, fn_count in result.get("python", [])],
        "unknown": list(result.get("unknown", [])),
        "skipped": int(result.get("skipped", 0)),
    }


def _deserialize_scan_result(data):
    python_items = []
    for item in data.get("python", []):
        if isinstance(item, (list, tuple)) and len(item) == 2:
            python_items.append((item[0], int(item[1])))
        elif isinstance(item, str):
            # Backward compatibility with older cache entries.
            python_items.append((item, 0))

    return {
        "robot": [(name, int(kw)) for name, kw in data.get("robot", [])],
        "python": python_items,
        "unknown": list(data.get("unknown", [])),
        "skipped": int(data.get("skipped", 0)),
    }


def _load_scan_cache(fingerprint, ttl_seconds, package_count, package_hash):
    if ttl_seconds <= 0 or not CACHE_PATH.exists():
        return None

    try:
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None

    if payload.get("version") != CACHE_VERSION:
        return None

    if payload.get("fingerprint") != fingerprint:
        return None

    if payload.get("package_count") != package_count:
        return None

    if payload.get("package_hash") != package_hash:
        return None

    created_at = float(payload.get("created_at", 0))
    if (time.time() - created_at) > ttl_seconds:
        return None

    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    return _deserialize_scan_result(data)


def _save_scan_cache(fingerprint, result, package_count, package_hash):
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": CACHE_VERSION,
            "created_at": time.time(),
            "fingerprint": fingerprint,
            "package_count": package_count,
            "package_hash": package_hash,
            "data": _serialize_scan_result(result),
        }
        CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    except Exception:
        # Cache write failure should never break scan output.
        pass

# ======================================================
# MAIN SCAN ENGINE
# ======================================================

def scan_modules(use_cache=True, cache_ttl=DEFAULT_SCAN_CACHE_TTL, force_refresh=False):
    """Scan installed modules & classify them."""
    fingerprint = _distribution_fingerprint()
    modules = _discover_modules()
    package_count, package_hash = _installed_packages_snapshot()

    if use_cache and not force_refresh:
        cached = _load_scan_cache(fingerprint, cache_ttl, package_count, package_hash)
        if cached is not None:
            console.log(
                f"[green][b]Using cached scan[/b][/green] "
                f"([cyan]{package_count} packages[/cyan], TTL {cache_ttl}s)\n"
            )
            return cached

    console.log(f"[magenta][b]Scanning [cyan]{len(modules)}[/cyan] modules...[/b][/magenta]\n")

    robot_libs = []
    python_libs = []
    unknown_libs = []
    skipped = 0

    for name in modules:
        if is_internal(name):
            skipped += 1
            continue

        category = classify(name)

        if category == "robot":
            is_robot, kw_count = probe_robot_keywords(name)

            lname = name.lower()
            trusted_name = (
                name in ROBOT_BUILTIN_LIBRARIES
                or lname.startswith("rpa")
                or lname.endswith("library")
                or "robotframework" in lname
            )
            has_internal_upper = any(c.isupper() for c in name[1:])

            if is_robot and (trusted_name or kw_count > 0 or has_internal_upper):
                robot_libs.append((name, kw_count))
            else:
                python_libs.append((name, probe_python_functions(name)))
        else:
            python_libs.append((name, probe_python_functions(name)))

    result = {
        "robot": robot_libs,
        "python": python_libs,
        "unknown": unknown_libs,
        "skipped": skipped
    }

    if use_cache:
        _save_scan_cache(fingerprint, result, package_count, package_hash)

    return result

# ======================================================
# PRINT RESULT (improved)
# ======================================================

def print_scan(result, show_all=False, filter_type=None):
    total_robot = len(result["robot"])
    total_python = len(result["python"])
    total_unknown = len(result["unknown"])
    total_skipped = result.get("skipped", 0)

    # Merge unknown into skipped
    merged_skipped = total_skipped + total_unknown

    total_all = total_robot + total_python + merged_skipped

    # ---------------- ROBOT SECTION ----------------
    if show_all or filter_type == "robot" or filter_type is None:
        table = Table(title=f"Robot Framework Libraries • [bold cyan]{total_robot}[/bold cyan] found",
                      title_style="bold yellow")
        table.title_justify = "left"
        table.add_column("Library", style="cyan", min_width=20)
        table.add_column("Keywords", style="green", min_width=5)
        for lib, kw in sorted(result["robot"]):
            table.add_row(lib, str(kw))

        console.print(table)
        console.print()

    # ---------------- PYTHON SECTION ---------------
    if show_all or filter_type == "python" or filter_type is None:
        table = Table(title=f"Python Modules • [bold cyan]{total_python}[/bold cyan] found",
                      title_style="bold yellow")
        table.add_column("Module", style="cyan")
        table.add_column("Functions", style="green", min_width=9)
        table.title_justify = "left"
        for mod, fn_count in sorted(result["python"], key=lambda item: item[0].lower()):
            table.add_row(mod, str(fn_count))

        console.print(table)
        console.print()

    # ---------------- INTERNAL MERGED --------------
    if show_all and merged_skipped:
        console.print(
            f"[dim] [bold cyan]{merged_skipped}[/bold cyan] internal/system modules skipped (hidden or not usable)[/dim]\n"
        )