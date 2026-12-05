"""
core.py
Main interactive engine for RF Explorer.
Handles:
    - interactive menu for Python & Robot Framework exploration
    - search & selection system
    - stable Ctrl+C behavior (always exit)
    - Back returns normally
"""
import importlib
import inspect
import contextlib
import re, sys
import os
import json
import time
import hashlib
from pathlib import Path
import site
import sysconfig
from rich.console import Console
from InquirerPy import inquirer

from rf_explorer.python_doc import show_python_doc
from rf_explorer.robot_doc import show_robot_doc, show_robot_library_doc
from rf_explorer.utils import (
    is_robot_library,
    build_libdoc_spec_with_dummies,
    build_libdoc_spec_with_safe_defaults,
    load_robot_library_doc,
)
from rf_explorer.scanner import scan_modules, suppress_output, _distribution_fingerprint

console = Console()

KEYWORD_CACHE_VERSION = 7
DEFAULT_KEYWORD_CACHE_TTL = 600
KEYWORD_CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "rf_explorer"
KEYWORD_CACHE_PATH = KEYWORD_CACHE_DIR / "keywords_cache.json"


def _normalize_libdoc_input(lib_name: str) -> str:
    """Accept user syntax 'Lib::arg1,arg2' and convert to libdoc 'Lib::arg1::arg2'."""
    if "::" not in lib_name:
        return lib_name

    base, arg_part = lib_name.split("::", 1)
    if not arg_part or "::" in arg_part or "," not in arg_part:
        return lib_name

    args = [a.strip() for a in arg_part.split(",") if a.strip()]
    if not args:
        return lib_name

    return f"{base}::" + "::".join(args)

# Try import Robot Framework
try:
    from robot.libdoc import LibraryDocumentation
except ImportError:
    LibraryDocumentation = None

# =============================================================================
# PYTHON: DISCOVERY
# =============================================================================

def list_python_functions(module_name: str, regex= None):
    """Return list of (name, object) for all public functions/classes."""

    if not module_name or not module_name.strip():
        console.print("\n[red] Module name cannot be empty.[/red]")
        return 
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError:
        console.print(f"\n[red] Module '{module_name}' not found or cannot be loaded.[/red]")
        return

    results = []

    # Functions
    for name, func in inspect.getmembers(module, inspect.isroutine):
        if not name.startswith("_"):
            results.append((name, func))

    # Classes + methods
    for cls_name, cls in inspect.getmembers(module, inspect.isclass):
        if cls_name.startswith("_"):
            continue

        results.append((cls_name, cls))

        for mname, method in inspect.getmembers(cls, inspect.isfunction):
            if not mname.startswith("_"):
                results.append((f"{cls_name}.{mname}", method))

    # Regex filter
    if regex:
        pattern = re.compile(regex, re.IGNORECASE)
        results = [(name, obj) for (name, obj) in results if pattern.search(name)]

    return results


# =============================================================================
# ROBOT FRAMEWORK: DISCOVERY
# =============================================================================

def _site_package_markers():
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
    markers = _site_package_markers()
    joined = "\n".join(markers)
    return len(markers), hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _serialize_keywords(keywords):
    rows = []
    for item in keywords:
        rows.append({
            "name": str(item.get("name", "")),
            "args": [str(arg) for arg in item.get("args", [])],
            "doc": str(item.get("doc", "")),
            "library": str(item.get("library", "")),
        })
    return rows


def _deserialize_keywords(data):
    out = []
    for item in data:
        out.append({
            "name": item.get("name", ""),
            "args": list(item.get("args", [])),
            "doc": item.get("doc", ""),
            "library": item.get("library", ""),
        })
    return out


def _load_keyword_cache(lib_name, ttl_seconds):
    if ttl_seconds <= 0 or not KEYWORD_CACHE_PATH.exists():
        return None

    try:
        payload = json.loads(KEYWORD_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None

    if payload.get("version") != KEYWORD_CACHE_VERSION:
        return None

    if payload.get("fingerprint") != _distribution_fingerprint():
        return None

    package_count, package_hash = _installed_packages_snapshot()
    if payload.get("package_count") != package_count:
        return None
    if payload.get("package_hash") != package_hash:
        return None

    entries = payload.get("entries") or {}
    entry = entries.get(lib_name)
    if not isinstance(entry, dict):
        return None

    created_at = float(entry.get("created_at", 0))
    if (time.time() - created_at) > ttl_seconds:
        return None

    data = entry.get("keywords")
    if not isinstance(data, list):
        return None

    return _deserialize_keywords(data)


def _save_keyword_cache(lib_name, keywords, resolved_name=None):
    try:
        package_count, package_hash = _installed_packages_snapshot()
        if KEYWORD_CACHE_PATH.exists():
            try:
                payload = json.loads(KEYWORD_CACHE_PATH.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
        else:
            payload = {}

        fingerprint = _distribution_fingerprint()
        if (
            payload.get("version") != KEYWORD_CACHE_VERSION
            or payload.get("fingerprint") != fingerprint
            or payload.get("package_count") != package_count
            or payload.get("package_hash") != package_hash
        ):
            payload = {}

        entries = payload.get("entries") if isinstance(payload.get("entries"), dict) else {}

        now = time.time()
        serialized = _serialize_keywords(keywords)
        entries[lib_name] = {"created_at": now, "keywords": serialized}
        if resolved_name and resolved_name != lib_name:
            entries[resolved_name] = {"created_at": now, "keywords": serialized}

        KEYWORD_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        out = {
            "version": KEYWORD_CACHE_VERSION,
            "fingerprint": fingerprint,
            "package_count": package_count,
            "package_hash": package_hash,
            "entries": entries,
        }
        KEYWORD_CACHE_PATH.write_text(json.dumps(out, ensure_ascii=True), encoding="utf-8")
    except Exception:
        pass

def _load_robot_keywords_with_cache(lib_name: str, cache_ttl=DEFAULT_KEYWORD_CACHE_TTL, suppress_errors=False):
    cached_keywords = _load_keyword_cache(lib_name, cache_ttl)
    if cached_keywords is not None:
        return cached_keywords

    with suppress_output() if suppress_errors else contextlib.nullcontext():
        keywords = _load_robot_keywords(lib_name, suppress_errors)

    if keywords is not None:
        _save_keyword_cache(lib_name, keywords, resolved_name=lib_name)
    elif suppress_errors:
        _save_keyword_cache(lib_name, [])
    return keywords


def _load_robot_keywords(lib_name, suppress_errors):
    libdoc, resolved_name = load_robot_library_doc(lib_name)
    if libdoc is None:
        if not suppress_errors:
            console.print(f"[red]{lib_name} is not a Robot Framework library.[/red]")
        return None

    keywords = [
        {"name": kw.name, "args": kw.args, "doc": kw.doc,
         "library": resolved_name.split("::", 1)[0]}
        for kw in libdoc.keywords
        if not kw.name.startswith("_")
    ]

    _enrich_resource_keywords(resolved_name, keywords, libdoc)
    _enrich_python_keywords(resolved_name, keywords)
    return keywords


def _resolve_python_keyword(method, keyword_name, depth=0):
    if depth >= 4 or not callable(method):
        return None
    wrapped = getattr(method, "__wrapped__", None)
    if wrapped is not None:
        return _resolve_python_keyword(wrapped, keyword_name, depth + 1)
    function = getattr(method, "__func__", method)
    if inspect.isfunction(function):
        closure = inspect.getclosurevars(function)
        targets = []
        for value in closure.nonlocals.values():
            if inspect.isfunction(value) or inspect.ismethod(value):
                target = _resolve_python_keyword(value, keyword_name, depth + 1)
                if target is not None:
                    targets.append(target)
        normalize = lambda name: re.sub(r"[\s_]+", "", name).casefold()
        names = [value for value in closure.nonlocals.values()
                 if isinstance(value, str) and normalize(value) == normalize(keyword_name)]
        for value in closure.globals.values():
            if not inspect.isclass(value):
                continue
            for name in names:
                target = inspect.getattr_static(value, name, None)
                if inspect.isfunction(target):
                    targets.append(target)
        targets = list(dict.fromkeys(targets))
        if len(targets) == 1:
            return targets[0]
        if len(targets) > 1:
            return None
    return method


def _python_keyword_arguments(method):
    arguments = []
    parameters = list(inspect.signature(method).parameters.values())
    if parameters and parameters[0].name in ("self", "cls"):
        parameters = parameters[1:]
    has_varargs = False
    for index, parameter in enumerate(parameters):
        if parameter.kind == inspect.Parameter.KEYWORD_ONLY and not has_varargs:
            arguments.append("*")
            has_varargs = True
        if parameter.kind == inspect.Parameter.VAR_POSITIONAL:
            has_varargs = True
        arguments.append(str(parameter))
        if parameter.kind == inspect.Parameter.POSITIONAL_ONLY and (
            index + 1 == len(parameters)
            or parameters[index + 1].kind != inspect.Parameter.POSITIONAL_ONLY
        ):
            arguments.append("/")
    return arguments


def _enrich_python_keywords(lib_name, keywords):
    pending = [item for item in keywords if not item["doc"] or _has_generic_keyword_arguments(item["args"])]
    if not pending:
        return
    with suppress_output():
        try:
            from robot.running.testlibraries import TestLibrary
            specs = [lib_name]
            for spec in (build_libdoc_spec_with_dummies(lib_name), build_libdoc_spec_with_safe_defaults(lib_name)):
                if spec and spec not in specs:
                    specs.append(spec)
            instance = None
            for spec in specs:
                try:
                    name, *args = spec.split("::")
                    instance = TestLibrary.from_name(name, args=args, create_keywords=False).instance
                    break
                except Exception:
                    continue
            if instance is None:
                return
            objects = [instance]
            seen = {id(instance)}
            for owner in list(objects):
                for value in vars(owner).values():
                    if hasattr(value, "__dict__") and not callable(value) and not inspect.ismodule(value) and id(value) not in seen:
                        seen.add(id(value))
                        objects.append(value)
            for item in pending:
                try:
                    normalize = lambda name: re.sub(r"[\s_]+", "", name).casefold()
                    candidates = []
                    for owner in objects:
                        names = {item["name"].lower().replace(" ", "_")}
                        for value in vars(owner).values():
                            if isinstance(value, dict):
                                for name, target in value.items():
                                    if isinstance(name, str) and normalize(name) == normalize(item["name"]):
                                        if isinstance(target, str):
                                            names.add(target)
                                        elif callable(target):
                                            candidates.append(target)
                        for name, method in inspect.getmembers(type(owner), inspect.isfunction):
                            if normalize(getattr(method, "robot_name", None) or name) == normalize(item["name"]):
                                names.add(name)
                        for name in names:
                            method = getattr(owner, name, None)
                            if callable(method):
                                candidates.append(method)
                    targets = {}
                    for candidate in candidates:
                        target = _resolve_python_keyword(candidate, item["name"])
                        if target is not None:
                            targets[getattr(target, "__func__", target)] = target
                    if len(targets) != 1:
                        continue
                    target = next(iter(targets.values()))
                    documentation = inspect.getdoc(target)
                    if not documentation:
                        continue
                    if not item["doc"]:
                        item["doc"] = documentation
                    if _has_generic_keyword_arguments(item["args"]):
                        arguments = _python_keyword_arguments(target)
                        if not _has_generic_keyword_arguments(arguments):
                            item["args"] = arguments
                except Exception:
                    continue
        except Exception:
            return


def _has_generic_keyword_arguments(arguments):
    return tuple(str(arg) for arg in arguments) in (
        ("*args",), ("*varargs",), ("*args", "**kwargs"), ("*varargs", "**kwargs"),
    )


def _enrich_resource_keywords(lib_name, keywords, libdoc):
    pending = [
        item for item in keywords
        if not item["doc"] or _has_generic_keyword_arguments(item["args"])
    ]
    if not pending:
        return

    module = None
    source_getter = None
    module_name = lib_name.split("::", 1)[0]
    with suppress_output():
        while module_name:
            try:
                module = importlib.import_module(module_name)
                break
            except Exception:
                module_name = module_name.rpartition(".")[0]
        if module is not None:
            source_getter = getattr(module, "get_keyword_source", None)
            if not callable(source_getter):
                source_getter = getattr(getattr(module, "ROBOT_LIBRARY", None), "get_keyword_source", None)

        definitions = {item.name: item for item in libdoc.keywords}
        resources = {}
        for item in pending:
            try:
                source = None
                if callable(source_getter):
                    source = source_getter(item["name"])
                source = source or getattr(definitions[item["name"]], "source", None)
                if not source:
                    continue
                path = Path(re.sub(r":\d+$", "", str(source)))
                if path.suffix.lower() not in (".resource", ".robot"):
                    continue
                if not path.is_absolute() and module is not None and getattr(module, "__file__", None):
                    path = Path(module.__file__).parent / path
                if path not in resources:
                    resources[path] = None
                    resource_doc = LibraryDocumentation(str(path))
                    resources[path] = {
                        re.sub(r"[\s_]+", "", keyword.name).casefold(): keyword
                        for keyword in resource_doc.keywords
                    }
                resource_keywords = resources[path]
                if not resource_keywords:
                    continue
                key = re.sub(r"[\s_]+", "", item["name"]).casefold()
                original = resource_keywords.get(key)
                if original is None:
                    continue
                if not item["doc"]:
                    item["doc"] = original.doc
                if _has_generic_keyword_arguments(item["args"]):
                    item["args"] = original.args
            except Exception:
                continue


def list_robot_keywords(lib_name: str, regex=None, quiet=False):
    
    if not lib_name or not lib_name.strip():
        console.print("[red]\n Library name cannot be empty.[/red]")
        return 

    if LibraryDocumentation is None:
        console.print("[red]Robot Framework is not installed.[/red]")
        return 

    lib_spec = _normalize_libdoc_input(lib_name)
    keywords = _load_robot_keywords_with_cache(lib_spec, suppress_errors=quiet)
    if keywords is None:
        return

    # Filter with regex if provided
    if regex:
        pattern = re.compile(regex, re.IGNORECASE)
        keywords = [k for k in keywords if pattern.search(k["name"])]

    return keywords


# =============================================================================
# ROBOT FRAMEWORK Keyword Browser
# =============================================================================
def interactive_keyword_browser(keyword_list):
    """
    Shows an interactive menu to browse found keywords.
    Clicking one shows documentation.
    """
    if not keyword_list:
        console.print("[yellow]No keywords matched your search.[/yellow]")
        return

    # Build choices for Inquirer
    choices = [
        f"{entry['lib']}.{entry['name']}"
        for entry in keyword_list
    ]
    choices.insert(0, "← Back")

    while True:
        selected = inquirer.select(
            message="Select a keyword:",
            choices=choices
        ).execute()

        if selected == "← Back":
            return

        # Find selected keyword
        for entry in keyword_list:
            if f"{entry['lib']}.{entry['name']}" == selected:
                show_robot_doc(entry, entry["lib"])
                console.print("\n[cyan]Press ENTER to go back...[/cyan]")
                input()
                break


# ---------------------------------------------------------------------------
# Search ALL nstalled Robot Framework libraries
# ---------------------------------------------------------------------------

def search_robot_keywords(pattern: str):
    """
    Search Robot Framework keywords across all detected Robot libraries.
    """
    # Get scanned modules list

    result = scan_modules()

    robot_libs = result["robot"]  
    matches = []
    regex = re.compile(pattern, re.IGNORECASE)

    # Search inside real Robot libraries
    for lib_name, kw_count in robot_libs:

        keywords = _load_robot_keywords_with_cache(
            lib_name,
            cache_ttl=DEFAULT_KEYWORD_CACHE_TTL,
            suppress_errors=True,
        )
        if not keywords:
            continue

        # Search matching keywords
        for kw in keywords:
            if regex.search(kw["name"]):
                matches.append({
                    "lib": kw.get("library") or lib_name,
                    "name": kw["name"],
                    "args": kw["args"],
                    "doc": kw["doc"],
                })

    # No result
    if not matches:
        console.print(f"[yellow] No keywords found matching:[/yellow] [cyan]{pattern}[/cyan]")
        return


    # Build choice list for interactive menu
    choices = [f"{m['lib']}.{m['name']}" for m in matches]
    choices.insert(0, "← Back")

    while True:
        console.print(f"[bold cyan]{len(matches)}[/bold cyan] [bold yellow]keywords Found[/bold yellow]\n")
        selected = inquirer.select(
            message= "Select a Keyword (Ctrl+C to exit):",
            choices=choices
        ).execute()

        # Back to CLI
        if selected == "← Back":
            return

    
        # Show selected keyword documentation
    
        for entry in matches:
            full = f"{entry['lib']}.{entry['name']}"
            if full == selected:
                show_robot_doc(entry, entry["lib"])
                console.print("\n[cyan]Press ENTER to continue...[/cyan]")
                input()
                break
            
# =============================================================================
# MENU SELECTION
# =============================================================================

def select_and_show(items, module_name=None, is_python=None, show_library_menu=False):
    """Displays menu and opens doc viewer."""

    if not items:
        console.print("[red]No items to display.[/red]")
        return

    # auto detect type
    if is_python is None:
        is_python = isinstance(items[0], tuple)

    requested_name = module_name
    if not is_python:
        module_name = items[0].get("library") or module_name

    console.print("\n[bold white]────────────────────────────────────────────[/bold white]")

    if is_python:
        console.print(f"[bold yellow]Module:[/bold yellow] [bold cyan]{module_name}[/bold cyan]")
        console.print(f"[bold yellow]Total functions:[/bold yellow] [bold cyan]{len(items)}[/bold cyan]")
    else:
        console.print(f"[bold yellow]Library:[/bold yellow] [bold cyan]{module_name}[/bold cyan]")
        console.print(f"[bold yellow]Total keywords:[/bold yellow] [bold cyan]{len(items)}[/bold cyan]")

    console.print("[bold white]────────────────────────────────────────────[/bold white]\n")

    if show_library_menu:
        library_doc = None
        overview_label = "Module documentation" if is_python else "Library documentation"
        items_label = "Functions and classes documentation" if is_python else "Keywords documentation"
        while True:
            selected = inquirer.select(
                message="Select documentation (Ctrl+C to exit):",
                choices=[overview_label, items_label, "← Back"],
                vi_mode=False,
            ).execute()
            if selected == "← Back":
                return
            if selected == overview_label:
                if is_python:
                    show_python_doc(importlib.import_module(module_name))
                else:
                    if library_doc is None:
                        with suppress_output():
                            library_doc, resolved_name = load_robot_library_doc(requested_name or module_name)
                    if library_doc is None:
                        console.print("[yellow]Library documentation could not be loaded.[/yellow]")
                    else:
                        show_robot_library_doc(library_doc, module_name)
                console.print("\n[cyan]Press ENTER to return...[/cyan]")
                input()
            elif selected == items_label:
                select_and_show(items, module_name, is_python=is_python)

    while True:
        # build choices
        if is_python:
            choices = [name for name, _ in items]
        else:
            choices = [kw["name"] for kw in items]

        choices.insert(0, "← Back")

        try:
            selected = inquirer.select(
                message="Select an item (Ctrl+C to exit):",
                choices=choices,
                vi_mode=False,
            ).execute()
        except KeyboardInterrupt:
            console.print("\n[red]Interruption detected. Exiting...[/red]")
            sys.exit(0)

        if selected == "← Back":
            console.print("[cyan]Returning to previous menu...[/cyan]\n")
            return

        # Python doc viewer
        if is_python:
            for name, func in items:
                if name == selected:
                    show_python_doc(func)
                    console.print("\n[cyan]Press ENTER to return...[/cyan]")
                    input()
                    break

        # Robot doc viewer
        else:
            for kw in items:
                if kw["name"] == selected:
                    show_robot_doc(kw, module_name)
                    console.print("\n[cyan]Press ENTER to return...[/cyan]")
                    input()
                    break

# =============================================================================
# MAIN INTERACTIVE ENGINE
# =============================================================================

def interactive():
    """Main interactive mode for RF Explorer."""
    while True:
        try:
            console.print(
                "[bold underline magenta]RF EXPLORER — Interactive Mode[/bold underline magenta]\n"
            )

            lib_type = inquirer.select(
                message="Library type:",
                choices=["python", "robot"]
            ).execute()

            module_name = inquirer.text(
                message="Library/Module name:"
            ).execute().strip()

            regex = inquirer.text(
                message="Regex filter (optional):"
            ).execute().strip() or None

            # PYTHON MODE
            if lib_type == "python":
                funcs = list_python_functions(module_name, regex)
                
                if not funcs:
                    console.print("[yellow] No public functions found.[/yellow]\n")
                    continue

                select_and_show(funcs, module_name, is_python=True, show_library_menu=regex is None)

            # ROBOT MODE
            else:
                kws = list_robot_keywords(module_name, regex, quiet=True)

                if kws:
                    select_and_show(kws, module_name, is_python=False, show_library_menu=regex is None)
                    continue

                console.print("[yellow] No public keywords found.[/yellow]\n")
                continue

        except KeyboardInterrupt:
            console.print("\n[red]Interruption detected. Exiting...[/red]")
            break


# Backward compatibility
main = interactive

if __name__ == "__main__":
    try:
        interactive()
    except KeyboardInterrupt:
        console.print("\n[red]Interruption detected. Exiting...[/red]")
        sys.exit(0)
    except Exception as e:
        console.print(f"[red]Unexpected error: {e}[/red]")
        sys.exit(1)