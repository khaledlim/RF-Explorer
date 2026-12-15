"""Running RF Explorer commands with the packages of another Python environment."""
import os
import subprocess
import sys
from pathlib import Path

SUPPORT_VARIABLE = "RF_EXPLORER_SUPPORT_PATH"


def other_interpreter(target):
    """Python executable of the requested target, or None when this interpreter is the target."""
    if not target:
        return None
    from rf_explorer.web.interpreters import is_server, resolve_interpreter
    python = resolve_interpreter(target)
    return None if is_server(python) else python


def without_target(argv):
    """The arguments of a command line without its --target option."""
    child = []
    skip = False
    for item in argv:
        if skip:
            skip = False
        elif item == "--target":
            skip = True
        elif not item.startswith("--target="):
            child.append(item)
    return child


_BOOTSTRAP = (
    "import os, sys\n"
    "sys.path.extend(p for p in os.environ.get('RF_EXPLORER_SUPPORT_PATH', '').split(os.pathsep) if p and p not in sys.path)\n"
    "from importlib import import_module\n"
    "import_module(os.environ['RF_EXPLORER_MODULE']).main()\n"
)


def run_in(python, module, argv, **options):
    """Runs ``module.main()`` with ``argv`` so that the target's packages come first and RF Explorer's come after."""
    from rf_explorer.web.interpreters import support_paths
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(Path(__file__).resolve().parents[1]), environment.get("PYTHONPATH")]))
    environment[SUPPORT_VARIABLE] = os.pathsep.join(support_paths())
    environment["RF_EXPLORER_MODULE"] = module
    return subprocess.run([str(python), "-c", _BOOTSTRAP, *argv], env=environment, check=False, **options)


def adopt_target_packages(directory):
    """In a delegated process, keep the target's packages first and borrow RF Explorer's dependencies."""
    support = os.environ.pop(SUPPORT_VARIABLE, "")
    if support:
        from rf_explorer.web.worker import use_target_environment
        use_target_environment(Path(directory).resolve(), support)
    return bool(support)
