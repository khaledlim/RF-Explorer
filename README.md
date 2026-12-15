# RF Explorer

![Python Version](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Status](https://img.shields.io/badge/status-stable-brightgreen)

PyPI: https://pypi.org/project/lib-explorer/  
GitHub: https://github.com/khaledlim/rf-explorer

RF Explorer is a local web and command-line toolkit for exploring Robot Framework
projects and Python environments. Audit repositories, inspect dependencies and
library documentation, find reusable keywords, and generate an SBOM.

## Highlights

- Interactive terminal mode (menu-driven UI with InquirerPy)
- Direct CLI mode for quick commands
- Python module exploration: functions, classes, methods, and docstrings
- Robot Framework library exploration: keywords, arguments, documentation, and examples
- Installed package listing with filtering
- Environment scan (Python, Robot Framework, or full)
- Global Robot keyword search
- Repository audits with interactive HTML reports and Robocop findings
- CycloneDX SBOM generation with optional vulnerability checks

## Installation

```bash
python -m pip install lib-explorer
```

The standard installation includes the web interface, Robocop analysis, SBOM
generation, and vulnerability auditing. No extras are required.
The legacy `lib-explorer[web]`, `lib-explorer[analysis]`, and `lib-explorer[sbom]`
install commands still work for compatibility.

## Quick Start

```bash
# Start the local web interface and open the URL printed in the terminal
rf-explorer start

# Interactive mode
rf-explorer

# Help and version
rf-explorer --help
rf-explorer --version
```

## Local Web Application

```bash
python -m pip install lib-explorer
rf-explorer start
# Choose another port if needed
rf-explorer start --port 8766
# Also show HTTP request logs (GET, POST, ...) in the console
rf-explorer start --logs
rf-explorer status
rf-explorer stop
```

Open the local URL printed by the command (normally `http://127.0.0.1:8765`).
Stop the server with Ctrl+C or `rf-explorer stop` from another terminal.

Use the moon/sun button in the top-right corner to switch between dark and
light mode. The app opens in dark mode by default; your choice is remembered
by the browser. New audit and SBOM HTML reports have their own
toggle beside the language menu. Embedded reports initially follow the app;
standalone reports open in light mode. JSON and Excel exports are unchanged.

### VS Code extension

RF Explorer has a companion extension for desktop VS Code (Windows, macOS and Linux).
It audits the folder you have open and shows the results inside VS Code. It needs
`lib-explorer` installed in a Python environment (`pip install lib-explorer`).

#### Install from VS Code

Open the Extensions view (**Ctrl+Shift+X**), search for **RF Explorer** and click
**Install**.

#### Install from a terminal

```bash
code --install-extension khaled-limam.rf-explorer
```

#### Install manually from a VSIX

Use this method when the Marketplace is not reachable. Build the VSIX from the
`vscode-extension` directory:

```bash
npx --yes @vscode/vsce package
```

Then, in VS Code, choose **Extensions → … → Install from VSIX…** and select
`rf-explorer-<version>.vsix`. You can also run
`code --install-extension rf-explorer-<version>.vsix`.

#### Get started

Open a Robot Framework folder in VS Code, press **Ctrl+Shift+P** and run:

| Command | What it does |
| --- | --- |
| **RF Explorer: Audit Workspace** | Scans the open folder and opens the **Inventory** |
| **RF Explorer: Repository Architecture** | Opens the dependency graph of the whole project |
| **Show RF Explorer Graph** | Graph of one file (also in the Explorer right-click menu on `.robot` and `.resource` files) |
| **RF Explorer: Robocop Config** | Opens the Robocop configuration in use |
| **RF Explorer: Import Robocop Diagnostics** | Imports a `robocop.json` from an audit |

You can also start from the web app: run a local folder audit, click the VS Code icon
in **Repository**, allow the browser to open VS Code and confirm the import. The web
button uses the `vscode://` protocol registered by desktop VS Code. If the browser
cannot open VS Code, use **RF Explorer: Import Robocop Diagnostics** and select the
`robocop.json` in the audit's job folder. The button is not available for older
reports, remote web sessions or audits of temporary Git clones.

#### What you get

- **Inventory**: libraries, resources, suites and tests, user keywords, standard and
  third-party keywords, variables and tags, with the keyword calls under each test and
  keyword. Point at **Imported ×N** to see who imports a file. A resource shipped by an
  installed Python package (for example `company-keywords`) is shown as a library with a
  **Package** badge. **Execution** lists the Robot Framework runs found in the project
  and previews their `log.html` and `report.html` inside VS Code.
- **Graph**: repository architecture or one file's dependencies. Click a node to
  highlight what it depends on and what depends on it, double-click (or press Enter)
  to open it. Resources that no file imports are tagged **Orphan**, files in an import
  cycle **Cycle**.
- **Robocop findings**: results are shown in the panel and in **Problems**, and refresh
  each time you save a `.robot` or `.resource` file. **Format** (`robocop format`) and
  **Auto-fix** (`robocop check --fix`, safe fixes only) modify files on disk, so they
  ask for confirmation and refuse to run with unsaved Robot files. Review the changes
  in Source Control. Saving a Robocop configuration file re-checks the findings.
- **Environment**, **Libraries**, **Keyword search** and **SBOM**: run
  `rf-explorer inspect` in the Python environment chosen with the **Python
  interpreter** selector (virtual environments and conda environments found on the
  machine, the open workspace folders and the `rfExplorer.interpreterFolders` setting
  are listed; **Enter interpreter path…** accepts any environment folder or `python`
  executable). They show installed packages and their details, library documentation,
  keyword search across the workspace and installed libraries, and a CycloneDX SBOM
  with an optional vulnerability audit (package names and versions are sent to PyPI
  advisory services by `pip-audit`). The SBOM can be limited to one library, by import
  name (`SeleniumLibrary`) or package name (`robotframework-seleniumlibrary`).
  The first environment scan can take about a minute.
- **Light and dark themes**: the moon/sun button at the top right switches between
  them and the choice is remembered.

#### Good to know

- Selecting a name opens it in the editor at its definition. Library imports and
  keywords use VS Code's **Go to Definition**, so the RobotCode extension (with the
  right Python interpreter) opens the library source, even outside the workspace.
- Changing the Python interpreter scans the workspace again; switching between
  **Repository** and **File Graph** reuses the last scan. Use the refresh button to
  scan again.
- The Robocop configuration used is the audit's explicit file, otherwise the project's
  `robocop.toml` (or `pyproject.toml` with `[tool.robocop]`), otherwise your personal
  RF Explorer file, which **RF Explorer: Robocop Config** offers to create from the
  bundled template.
- Scanning requires a trusted local workspace and an RF Explorer installation
  supporting `audit --export-graphs`, `audit --export-robocop` and `inspect`. If
  needed, set **RF Explorer: Executable** to the full path of the executable.
- Progress appears in the status bar (Format and Auto-fix use a notification), and a
  finished SBOM is announced with an **Open report** button.

### Screenshots

**Inventory** (VS Code extension)

![Inventory of libraries, resources, tests and keywords in VS Code](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-1-inventory.png)

**Repository architecture**, with unused resources tagged **Orphan**

![Dependency graph of a Robot Framework project with orphan resources](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-2-architecture.png)

**Robocop findings**

![Robocop findings with Format and Auto-fix](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-3-robocop.png)

**Python environment**

![Python interpreter, operating system and installed packages](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-4-environment.png)

**Library documentation**

![Documentation and keywords of the Collections library](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-5-libraries.png)

**Keyword search**

![Keyword search results across installed libraries](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-6-keyword-search.png)

**SBOM and vulnerabilities**

![SBOM summary with components, relationships and advisories](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-7-sbom.png)

**SBOM report** (web application)

![Standalone SBOM report with component and dependency totals and the first rows of the component inventory](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/09-sbom-vulnerabilites.png)

### Team server (network access, no login)

Run on a server to let team members use it from their browsers:

```bash
rf-explorer start --host 0.0.0.0 --port 8765
```

Team members open `http://<server-name>:8765`. Requests are accepted for any host name
by default when `--host` is not loopback; restrict it with `--allowed-host <name>` (repeatable).
Audits then run on the server: local folders refer to the server's files, and Git URLs are cloned there.
There is **no authentication**: anyone who can reach the port can run audits. Only expose it on a trusted internal network.
Each person can also keep running `rf-explorer start` on their own PC for local audits.

For private Git repositories, open **Git credentials** in the Git repository section. Enter a password or personal access token; the username is optional (GitHub uses `x-access-token` when it is empty).
Credentials are optional and used only for that clone: they are not saved in the audit files or the URL. Git 2.31 or newer is required for this.
The application provides repository audits, Python/Robot library documentation,
environment discovery and global Robot keyword search using the server's interpreter.
Choose a local folder or an HTTPS/SSH Git URL and branch, select audit scopes, and
optionally upload a TOML config or enter its path. Without a config, Robocop retains
its normal configuration discovery. Git repositories require the Git executable;
private repository authentication must already be configured in Git. Credentials
must not be included in repository URLs.

Each task runs in a separate Python process. Reports can be previewed in the app,
opened separately, or downloaded as HTML/JSON; the raw Robocop log can be viewed
and downloaded too. Recent audit sessions remain available after restarting.
Artifacts are stored under `%LOCALAPPDATA%/rf_explorer/web/jobs` on Windows or
`~/.local/share/rf_explorer/web/jobs` elsewhere, outside the audited project.
Clones and temporary caches are removed when tasks finish or are cancelled. Stop the
server with Ctrl+C. The server binds to loopback by default, and reports run in a sandboxed
preview. Audit only trusted repositories: imported Robot libraries can execute
Python code during discovery. Do not expose this application through a public proxy.

The UI serves HTMX (2.0.4) and Lucide (0.468.0) locally, with no CDN dependency.

## CLI Usage

```bash
rf-explorer
rf-explorer --help
rf-explorer --version

rf-explorer python <module> [regex|--all]
rf-explorer robot <library> [regex|--all]

rf-explorer --list
rf-explorer --list --filter <text>

rf-explorer --scan robot
rf-explorer --scan python
rf-explorer --scan --all

rf-explorer --search <keyword-or-regex>

rf-explorer audit --path <folder-path> --all
rf-explorer audit --path <folder-path> --all --export-html report.html
rf-explorer audit --path <folder-path>  --tests --keywords --variables
rf-explorer audit --path <folder-path> --tests --keywords --technical-keywords --docs --executions

```

## SBOM remediation impact

The standard installation includes SBOM generation and vulnerability auditing:

```bash
python -m pip install lib-explorer
```

Generate an audited HTML SBOM by enabling the vulnerability check in the web
interface or by running `rf-explorer sbom --audit`. In the web interface, the
SBOM uses the selected Python interpreter unless you enter a different
environment path. It excludes packages injected through `PYTHONPATH` or the
user site. The report opens
in English and offers the same seven languages as the audit report. It ends
with **Remediation impact**. The inventory keeps all detected installations and
flags distributions with multiple installed versions. The audit checks each
distinct distribution/version pair once, without changing the target environment.
Each fix listed by an advisory
is checked separately against the declared Python requirements of the selected
environment, including packages outside a library-scoped inventory. The report
groups equivalent target versions and only flags ambiguous installed metadata
when it affects the update being checked. The report
shows only targets with blockers, existing conflicts, or fixes that are missing
or could not be fully checked. A target matching the latest PyPI release is
marked **latest**, as in the vulnerability table. No packages are installed. This is not a Conda solve,
an extras or distribution-file compatibility check, or a runtime test.

### Troubleshooting: CycloneDX not found on Linux

CycloneDX is installed automatically as a dependency of `lib-explorer`. If
RF Explorer 1.2.x reports `No module named cyclonedx_py` when generating a SBOM,
run RF Explorer in a dedicated environment (venv or pipx), or ask your
administrator to make CycloneDX available to the Python interpreter running
the RF Explorer server.

install CycloneDX and check that it is available without user-site packages:

```bash
sudo env PYTHONNOUSERSITE=1 /usr/bin/python3 -m pip install --no-user 'cyclonedx-bom==7.6.0'
PYTHONNOUSERSITE=1 /usr/bin/python3 -m cyclonedx_py --version
```

Replace `/usr/bin/python3` in both commands if the server uses a different
interpreter. If pip reports `externally-managed-environment`, do not override
that protection; use a dedicated environment or follow your server's package
installation policy. Run the verification and restart RF Explorer with your
normal user account, then generate a new SBOM. You do not need to install
CycloneDX in the environment being audited.

## Examples

### Explore a Python module

```bash
rf-explorer python requests
rf-explorer python requests get
rf-explorer python requests --all
```

### Explore a Robot Framework library

```bash
rf-explorer robot JSONLibrary
rf-explorer robot JSONLibrary Convert
rf-explorer robot JSONLibrary --all
```

### List installed packages

```bash
rf-explorer --list
rf-explorer --list --filter py
```

### Scan environment

```bash
rf-explorer --scan robot
rf-explorer --scan python
rf-explorer --scan --all
```

When the web app opens, it loads the cached **Environment** results for the last
selected Python interpreter (the server interpreter by default). If no result
exists, it starts a scan in the background or follows one already in progress.
**Environment** shows a wait cursor while the scan is running.
The **Environment** page shows the hostname and OS of the scan
worker, alongside the selected Python version and interpreter path. The
hostname is not included in SBOM exports. **Scan environment**
refreshes the results manually, including older results without system information.

On Windows, Linux, and macOS, RF Explorer looks for interpreters on `PATH` and
in common Conda, pyenv, and virtual environment locations. To discover Python
environments in additional trusted folders, set `RF_EXPLORER_INTERPRETER_ROOTS`
before starting the web app. Use absolute paths separated by `;` on Windows
or `:` on Linux and macOS. For example, use `D:\Projects;E:\Automation` on
Windows or `$HOME/projects:/opt/automation` on Linux and macOS. Discovery is
bounded and checks immediate children of configured folders before searching
deeper. It probes the Python executables it finds; do not add untrusted folders.
You can also enter a specific interpreter or environment folder in the Python picker.
Enter a path on the machine that runs RF Explorer (for example,
`/home/user/project/.venv/bin/python` or `D:\Projects\Robot\.venv\Scripts\python.exe`).

### Search Robot keywords globally

```bash
rf-explorer --search browser
```

Keyword searches reuse the environment scan cache (5 minutes) and the per-library
keyword cache (10 minutes), across CLI invocations and search patterns. Both
caches are invalidated when the Python environment or installed packages change.
Library discovery messages are suppressed during searches; libraries that cannot
be loaded are skipped and cached for the keyword cache lifetime.

Dynamic keyword documentation and arguments are read through Robot Framework
Libdoc, including snake_case and camelCase dynamic APIs. For libraries that wrap
Robot resources, missing documentation and generic `*args` can also be recovered
from `.resource`/`.robot` sources exposed by Libdoc or `get_keyword_source`.
This enrichment is shared by library exploration and keyword search, and cached.
Existing documentation and explicit arguments are preserved. If no documentation
or usable source is exposed by a library, RF Explorer cannot reconstruct it.

### Audit Robot project content

```bash
rf-explorer audit --path <folder-path> --all --export-html audit.html
rf-explorer audit --path <folder-path> --all --export-html audit.html --language fr
rf-explorer audit --path <folder-path> --all --export-json audit.json
rf-explorer audit --path <folder-path> --all --export-excel audit.xlsx
rf-explorer audit --path <folder-path> --tests --keywords --variables
rf-explorer audit --path <folder-path> --technical-keywords --export-html audit.html
rf-explorer audit --path <folder-path> --technical-keywords --library SeleniumLibrary --export-html audit.html
rf-explorer audit --path <folder-path> --docs --no-executions
rf-explorer audit --path <folder-path> --all --export-html audit.html --no-robocop
rf-explorer audit --path <folder-path> --config robocop.toml --all --export-html audit.html
rf-explorer audit --default-config
```

The HTML report includes an **Analysis** tab with audit metrics, a phased improvement
plan, and filterable Robocop findings. In the web app, **Repository → Preview** opens
embedded Robot Framework `log.html` and `report.html` files in an isolated frame
without changing the audit report's script policy. Robocop is installed by default with
`python -m pip install lib-explorer`. Use `--no-robocop` to
skip linting; the rest of the analysis report is still generated. Robocop findings are
written to a temporary JSON file and are not added to the scanned repository.
The improvement plan also lists the keyword-definition files and test suites behind its
evidence, and flags hard-coded credentials (passwords, usernames, API keys, tokens,
private keys) in `.robot`, `.resource` and common configuration files. Detection is a
static heuristic: only locations are reported, never the matched values, and Excel or
CSV datasets are not scanned.
The improvement plan lists orphan resources before import and path findings.
An orphan resource has no importer detected within the repository.
Without `--config`, RF Explorer passes neither `--config` nor `--ignore-file-config`
to Robocop and does not load its personal configuration automatically. Robocop uses
its normal discovery: it may load a project's `robocop.toml` or `[tool.robocop]` in
`pyproject.toml`, otherwise it uses its built-in defaults.
Run `rf-explorer audit --default-config` (no `--path` required) to display and edit
the personal file under `%APPDATA%/rf-explorer/` on Windows or
`$XDG_CONFIG_HOME/rf-explorer/` on Linux/macOS. This does not activate it automatically:
pass its path with `--config <file>` to use it for an audit. Relative paths resolve
from `--path`. If the explicit file is missing, RF Explorer continues with Robocop's
normal configuration discovery.

The audit keeps the existing `Keywords` analysis. Add `--technical-keywords`
to generate a separate `Technical keywords` section containing only technical
keywords used by tests. `--library` or `-lib` restricts this section
to one imported library. `--docs` includes Markdown files that
contain Robot test cases. `output.xml` files are analyzed by default to
correlate executed tests with their keywords; use `--no-executions` to disable
this analysis. `--execution` and `--executions` are accepted aliases. Add
`--variables` when variables are required, or use `--all`. Files matching `*.robot.md` are analyzed from
their fenced `robot` or `robotframework` code blocks. `--language` sets the default language of the HTML
report (`en`, `fi`, `fr`, `it`, `nl`, `pt-br`, `pt-pt`); it can also be switched from the report itself.

## Notes

- Requires Python 3.9+
- Works best in a terminal that supports colors

## License

MIT (see LICENSE)
