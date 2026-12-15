# RF Explorer

Explore the dependencies of your Robot Framework project and audit it from VS Code.

- **Inventory**: libraries, resources, suites, tests, keywords, variables, tags and test runs, with go-to-source.
- **Graph**: repository architecture and per-file graphs, with orphan resources and import cycles tagged.
- **Robocop findings**: shown in the panel and in the Problems view, with Format and Auto-fix.
- **Environment, Libraries, Keyword search, SBOM**: inspect any Python environment, read library documentation and
  generate a CycloneDX SBOM with a vulnerability audit.

![Inventory of libraries, resources, tests and keywords](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-1-inventory.png)

![Dependency graph with orphan resources tagged](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-2-architecture.png)

![Robocop findings with Format and Auto-fix](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-3-robocop.png)

![Library documentation and keywords](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-5-libraries.png)

![Keyword search results](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-6-keyword-search.png)

![SBOM and vulnerability audit](https://raw.githubusercontent.com/khaledlim/RF-Explorer/main/img/vscode-7-sbom.png)

## Requirements

1. **Python 3.9 or later** with **RF Explorer** installed (this also installs Robot Framework and Robocop):

   ```
   pip install lib-explorer
   ```

   The `rf-explorer` command must be on your `PATH`. Otherwise set **RF Explorer: Executable** in the settings to its full path.

2. **Optional**: the [RobotCode](https://marketplace.visualstudio.com/items?itemName=d-biehl.robotcode) extension.
   RF Explorer uses it to jump to the definition of a library or keyword. Without it, RF Explorer opens the source
   file it found itself. No separate Robocop extension is needed.

## How to use

Open your Robot Framework folder, press **Ctrl+Shift+P** (Cmd+Shift+P on macOS) and type **RF Explorer**:

| Command | What it does |
| --- | --- |
| `RF Explorer: Audit Workspace` | Scans the workspace and opens the panel on the Inventory. |
| `RF Explorer: Repository Architecture` | Opens the panel on the dependency graph of the whole project. |
| `Show RF Explorer Graph` | Graph of one `.robot` or `.resource` file (also in the Explorer right-click menu). |
| `RF Explorer: Robocop Config` | Opens the Robocop configuration used for the project, to read or edit. |
| `RF Explorer: Import Robocop Diagnostics` | Imports the findings of an audit started from the RF Explorer web application. |

Pick the Python environment to inspect with **Python interpreter** at the top of the panel.

## Settings

- **RF Explorer: Executable**: the `rf-explorer` command or its full path.
- **RF Explorer: Interpreter Folders**: extra folders searched for virtual environments.

The workspace must be trusted: RF Explorer runs your local `rf-explorer` command.

Licensed under the MIT license. Icons by [Lucide](https://lucide.dev) (ISC).
