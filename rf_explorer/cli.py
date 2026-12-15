"""
cli.py
Command-line interface entry point for RF Explorer.
Handles:
    - interactive mode
    - direct CLI mode (python/robot + regex)
    - --scan modeF
    - --list mode
    - custom help/version
"""
import importlib, sys
from rich.console import Console

console = Console()

from rf_explorer import __version__ as VERSION


ASCII_LOGO = r"""
  _____  ______    _____            _                      
 |  __ \|  ____|  | ____|_  ___ __ | | ___  _ __ ___  _ __ 
 | |__) | |__     |  _| \ \/ / '_ \| |/ _ \| '__/ _ \  '__|
 |  _  /|  __|    | |___ >  <| |_) | | (_) | | |  __/| |  
 |_| \_\|_|       |_____/_/\_\ .__/|_|\___/|_|  \___ |_|
                             |_|                      
                         RF EXPLORER
                                 
"""
# =============================================================================
# HELP
# =============================================================================

def print_help():
    console.print(ASCII_LOGO, style="magenta")

    console.print(
        "[bold cyan]Usage:[/bold cyan]\n"
        "  rf-explorer                       Run interactive explorer\n"
        "  rf-explorer --help                Show help message\n"
        "  rf-explorer --version             Show version\n"
        "  rf-explorer start [--port 8765]   Start the web application (Ctrl+C to quit)\n"
        "  rf-explorer start --host 0.0.0.0  Listen on the network (team server, no login)\n"
        "  rf-explorer start --allowed-host NAME  Accept requests for this host name (repeatable)\n"
        "  rf-explorer start --logs          Also show HTTP request logs (GET, POST, ...)\n"
        "  rf-explorer stop                  Stop the web application\n"
        "  rf-explorer status                Show whether the web application is running\n"
        "\n"
        "  rf-explorer --scan                Scan Python & Robot libraries\n"
        "  rf-explorer --scan robot          Scan only Robot Framework libs\n"
        "  rf-explorer --scan python         Scan only Python modules\n"
        "  rf-explorer --scan --all          Full scan + unknown modules\n"
        "\n"
        "  rf-explorer --list                Equivalent of 'pip list'\n"
        "  rf-explorer --list --filter       Equivalent of 'pip list' with filter\n"
        "  rf-explorer --search <[bold magenta]keyword[/bold magenta]>    Search robot keywords in libraries\n"
        "\n"
        "  rf-explorer python <[bold magenta]module[/bold magenta]> [regex |--all]\n"
        "  rf-explorer robot <[bold magenta]library[/bold magenta]> [regex | --all]\n"
        "  rf-explorer audit [audit-options]\n"
        "  rf-explorer sbom [--venv <path>] [--library <name>] [--audit] [--format html excel json]\n"
        "  rf-explorer inspect <environment|library|search|sbom> --output <file.json>   JSON for editor integrations\n"
       
    )

# =============================================================================
# MAIN
# =============================================================================

def _cli_impl():
    args = sys.argv[1:]

    if args and args[0] in ("start", "stop", "status"):
        from rf_explorer.web import service
        raise SystemExit(getattr(service, args[0])(args[1:]))

    # ------------------------------------
    # HELP / VERSION
    # ------------------------------------
    if len(args) == 1 and args[0] in ("--help", "-h"):
        print_help()
        return

    if len(args) == 1 and args[0] in ("--version", "-v"):
        console.print(f"rf-explorer version [bold green]{VERSION}[/bold green]")
        return

    # ------------------------------------
    # INTERACTIVE (no args)
    # ------------------------------------
    if len(args) == 0:
        console.print(ASCII_LOGO, style="magenta")
        try:
            from rf_explorer.core import interactive
            interactive()
        except KeyboardInterrupt:
            console.print("\n[red]Interruption detected. Exiting...[/red]")
        return

    # =============================================================================
    # --LIST : pip list
    # =============================================================================
    if args[0] == "--list":

        filter_value = None
        i = 1

        while i < len(args):
            arg = args[i]

            if arg in ("--filter", "-f"):
                if i + 1 >= len(args):
                    console.print("[red]ERROR: Missing value after --filter/-f[/red]")
                    return
                filter_value = args[i + 1]
                i += 2
                continue

            console.print(f"[red]ERROR: Unexpected argument:[/red] {arg}")
            return

        from rf_explorer.utils import list_installed_packages
        list_installed_packages(filter_value)
        return

    # =============================================================================
    # --SCAN : module scanning
    # =============================================================================
    if args[0] == "--scan":

        # --- No argument after --scan → ERROR ---
        if len(args) == 1:
            console.print(
                "[red]ERROR: --scan requires one of:[/red]\n"
                "  robot | python | --all\n"
                "\n[magenta]Examples:[/magenta]\n"
                "  rf-explorer --scan robot\n"
                "  rf-explorer --scan python\n"
                "  rf-explorer --scan --all\n"
            )
            return

        mode = args[1]

        # --- Invalid mode → ERROR ---
        if mode not in ("robot", "python", "--all"):
            console.print(
                f"[red]ERROR: Invalid scan mode '{mode}'[/red]\n"
                "Valid options are:\n"
                "  robot | python | --all\n"
            )
            return

        # --- Extra arguments → ERROR ---
        if len(args) > 2:
            extra = " ".join(args[2:])
            console.print(
                f"[red]ERROR: Unexpected extra arguments:[/red] {extra}\n"
                f"Usage: rf-explorer --scan {mode}\n"
            )
            return

        # --- Normal execution ---
        filter_type = None
        show_all = False

        if mode == "robot":
            filter_type = "robot"
        elif mode == "python":
            filter_type = "python"
        elif mode == "--all":
            show_all = True

        from rf_explorer.scanner import scan_modules, print_scan
        result = scan_modules()
        print_scan(result, show_all=show_all, filter_type=filter_type)
        return

    # =============================================================================
    # --SEARCH : keyword search
    # =============================================================================

    if args[0] == "--search":

        try:
            # Missing argument
            if len(args) == 1:
                console.print(
                    "[red]ERROR:[/red] --search requires a keyword or regex.\n"
                    "\n[magenta]Examples:[/magenta]\n"
                    "  rf-explorer --search browser\n"
                    "  rf-explorer --search json\n"
                    "  rf-explorer --search file\n"
                )
                return

            pattern = args[1]

            # Extra unexpected arguments
            if len(args) > 2:
                console.print(
                    f"[red]ERROR:[/red] Unexpected extra arguments: {' '.join(args[2:])}\n"
                    "Usage:\n"
                    "  rf-explorer --search <keyword or regex>\n"
                )
                return
            
            if pattern.startswith("-"):
                console.print(
                    f"[red]ERROR:[/red] Invalid search parameter: [yellow]{pattern}[/yellow]\n")
                return
            
            # Execute the search
            try:
                from rf_explorer.core import search_robot_keywords
                search_robot_keywords(pattern)
            except KeyboardInterrupt:
                console.print("[yellow]Search cancelled by user.[/yellow]")
                return
            except Exception as e:
                console.print(
                    "[red]ERROR during search execution.[/red]\n"
                )
                return

            return

        except KeyboardInterrupt:
            console.print("\n[yellow] Search cancelled by user.[/yellow]")
            return

        except Exception as e:
            console.print("[red]FATAL ERROR in --search[/red]")
            return

    # =============================================================================
    # AUDIT MODE
    # =============================================================================
    if args[0] == "audit":
        from rf_explorer.audit.cli import run_cli
        raise SystemExit(run_cli(args[1:], prog="rf-explorer audit"))

    # =============================================================================
    # INSPECT MODE (JSON output for editor integrations)
    # =============================================================================
    if args[0] == "inspect":
        from rf_explorer.inspect_cli import run_cli
        raise SystemExit(run_cli(args[1:], prog="rf-explorer inspect"))

    # =============================================================================
    # SBOM MODE
    # =============================================================================
    if args[0] == "sbom":
        try:
            from rf_explorer.sbom.cli import main as sbom_main
        except ImportError:
            console.print("[red]SBOM dependencies are missing. Run: python -m pip install lib-explorer[/red]")
            return
        raise SystemExit(sbom_main(args[1:]))
        
    # =============================================================================
    # PYTHON MODE
    # =============================================================================
    if args[0] == "python":
        if len(args) < 2:
            console.print("[red]Usage: rf-explorer python <module> [regex|--all][/red]")
            return

        module = args[1]

        try:
            importlib.import_module(module)
        except ModuleNotFoundError:
            console.print(f"[red]Module '{module}' was not found.[/red]")
            return

        regex = None
        if len(args) >= 3 and args[2] not in ("--all", "-all"):
            regex = args[2]

        from rf_explorer.core import list_python_functions, select_and_show
        funcs = list_python_functions(module, regex)

        if regex and not funcs:
            console.print(f"[yellow]No functions matching '{regex}' found.[/yellow]")
            return

        if not regex and not funcs:
            console.print(f"[red]Module '{module}' has no public functions.[/red]")
            return

        try:
            select_and_show(funcs, module, is_python=True, show_library_menu=regex is None)
        except KeyboardInterrupt:
            console.print("[red]Interruption detected. Exiting...[/red]")
        return

    # =============================================================================
    # ROBOT MODE
    # =============================================================================

    if args[0] == "robot":

        if len(args) < 2:
            console.print("[red]Usage: rf-explorer robot <library> [regex|--all][/red]")
            return

        library = args[1]

        regex = None
        if len(args) >= 3 and args[2] not in ("--all", "-all"):
            regex = args[2]

        from rf_explorer.core import list_robot_keywords, select_and_show
        kws = list_robot_keywords(library, regex, quiet=True)

        if kws:
            try:
                select_and_show(kws, library, is_python=False, show_library_menu=regex is None)
            except KeyboardInterrupt:
                console.print("[red]Interruption detected. Exiting...[/red]")
            return

        console.print(f"[red]Library '{library}' not found or cannot be loaded as Robot library.[/red]")

        if regex:
            console.print(f"[yellow]No keywords matching '{regex}' found.[/yellow]")
            return

        if not regex:
            console.print(f"[yellow]Library '{library}' has no public keywords.[/yellow]")
            return
        return
    
    # =============================================================================
    # UNKNOWN COMMAND
    # =============================================================================
    console.print(
        f"[red]Unknown command:[/red] {args[0]}\n"
        "Use: rf-explorer --help"
    )


def cli():
    """CLI entry point with global Ctrl+C handling for non-interactive commands."""
    try:
        _cli_impl()
    except KeyboardInterrupt:
        console.print("\n[yellow]Operation cancelled by user.[/yellow]")
