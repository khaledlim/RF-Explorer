"""Workspace graphs and inventory for editor integrations (no source previews)."""
import json
import os
import re
from pathlib import Path

from ..scanner.project_scanners import (
    _FIXTURE_BRACKETS, _FIXTURE_SETTINGS, _called_keywords, _fixture_calls, _kw_lookup, _split_cells,
)
from ..scanner.project_scanners import _keyword_key as _scanner_key
from .html import (
    _installed_resource, _keyword_key, _keyword_usage_data, _relative_path, _repository_data,
    _setting_usage_key, _test_usage_key,
)

_SECTION = re.compile(r"^\*+\s*([^*]+?)\s*\**\s*$")
_SECTION_KINDS = {
    "test case": "tests", "test cases": "tests", "task": "tests", "tasks": "tests",
    "keyword": "keywords", "keywords": "keywords",
    "variable": "variables", "variables": "variables",
}
_CELL = re.compile(r"\S+(?: \S+)*")


def _line_key(name):
    return re.sub(r"[\s_]+", "", str(name or "")).casefold()


def _column(raw, name):
    """0-based column of a keyword name in a Robot row, favouring a cell that is the name itself."""
    cells = [(match.group(), match.start()) for match in _CELL.finditer(raw)]
    for text, start in cells:
        if text == name or text.endswith(" " + name):
            return start + len(text) - len(name)
    for text, start in cells:
        if name in text:
            return start + text.index(name)
    return None


def _call_sites(root, relatives):
    """First place where each library is imported and each keyword is called, for go-to-definition."""
    libraries, calls = {}, {}
    for relative in relatives:
        section = None
        try:
            with open(os.path.join(root, relative), encoding="utf-8") as handle:
                rows = list(enumerate(handle, 1))
        except (OSError, UnicodeDecodeError):
            continue
        for number, raw in rows:
            raw = raw.rstrip("\r\n")
            if raw.startswith("*"):
                header = _SECTION.match(raw.strip())
                name = header.group(1).strip().casefold() if header else ""
                section = "settings" if name.startswith("setting") else _SECTION_KINDS.get(name)
                continue
            if section not in ("settings", "tests", "keywords") or not raw.strip() or raw.lstrip().startswith(("#", "|")):
                continue
            cells = _split_cells(raw)
            if not cells:
                continue
            names = []
            if section == "settings":
                first = cells[0].casefold()
                if first == "library" and len(cells) > 1:
                    column = _column(raw, cells[1])
                    if column is not None:
                        libraries.setdefault(cells[1].casefold(), {"path": relative, "line": number, "column": column + 1})
                elif first in _FIXTURE_SETTINGS:
                    names = _fixture_calls(cells)
            elif raw[:1] in " \t" and cells[0] != "...":
                names = _fixture_calls(cells) if cells[0].casefold() in _FIXTURE_BRACKETS else (
                    [] if cells[0].startswith("[") else _called_keywords(cells))
            for name in names:
                column = _column(raw, name)
                if column is None:
                    continue
                prefix, dot, _ = name.rpartition(".")
                if dot and " " not in prefix:
                    column += len(prefix) + 1
                calls.setdefault(_keyword_key(name), {"path": relative, "line": number, "column": column + 1})
    return libraries, calls


def _definition_lines(file_path):
    """Return the 1-based line of each test, keyword and variable defined in a Robot file."""
    found = {"tests": {}, "keywords": {}, "variables": {}}
    section = None
    try:
        with open(file_path, encoding="utf-8") as handle:
            for number, raw in enumerate(handle, 1):
                if raw.startswith("*"):
                    header = _SECTION.match(raw.strip())
                    section = _SECTION_KINDS.get(header.group(1).strip().casefold()) if header else None
                    continue
                if not section or raw[:1] in " \t\r\n" or raw.startswith(("#", "...")):
                    continue
                cells = _split_cells(raw)
                if not cells:
                    continue
                key = cells[0].rstrip("= ").strip() if section == "variables" else _line_key(cells[0])
                found[section].setdefault(key, number)
    except (OSError, UnicodeDecodeError):
        pass
    return found


class _Lines:
    def __init__(self, root):
        self.root = root
        self._cache = {}

    def get(self, relative):
        if relative not in self._cache:
            self._cache[relative] = _definition_lines(os.path.join(self.root, relative))
        return self._cache[relative]

    def find(self, relative, section, name):
        if not relative or not relative.casefold().endswith((".robot", ".resource")):
            return None
        key = name.rstrip("= ").strip() if section == "variables" else _line_key(name)
        return self.get(relative)[section].get(key)


class _Places:
    """Resolves libraries and their keywords to source files; files outside the project are flagged."""

    def __init__(self, result, root, sites=({}, {})):
        self.result = result
        self.root = root
        self.lines = _Lines(root)
        self.external = set()
        self.library_sites, self.call_sites = sites
        self.keywords = {}
        for item in result.files:
            if item.get("type") == "keywords" and item.get("keyword_type") == "technical":
                for name in item.get("values", []):
                    key = _keyword_key(name)
                    place = {**(self.keyword(item.get("file"), name) or {}),
                             **({"site": self.call_sites[key]} if key in self.call_sites else {})}
                    if place:
                        self.keywords.setdefault(key, place)

    def place(self, source, line):
        if not source or not os.path.isfile(str(source)):
            return None
        absolute = os.path.abspath(str(source))
        relative = _relative_path(absolute, self.root)
        place = {"path": relative}
        if relative.startswith("..") or os.path.isabs(relative):
            place = {"path": absolute, "external": True}
            self.external.add(absolute)
        if isinstance(line, int) and line > 0:
            place["line"] = line
        return place

    def library(self, name):
        place = self.place(*self.result.library_locations.get(_scanner_key(name), (None, None))) or {}
        site = self.library_sites.get(str(name).strip().casefold())
        return {**place, **({"site": site} if site else {})} or None

    def keyword(self, library, name):
        key = f"{_scanner_key(library)}::{_kw_lookup(name)}"
        return self.place(*self.result.keyword_locations.get(key, (None, None)))


def _locate_nodes(graph, relative, places):
    for node in graph["nodes"]:
        kind = node["kind"]
        if kind == "test":
            line = places.lines.find(relative, "tests", node["label"])
        elif kind == "user":
            line = places.lines.find(node.get("path") or (relative if node.get("defined") else None),
                                     "keywords", node.get("reveal") or node["label"])
        elif kind == "technical":
            node.update(places.keywords.get(_keyword_key(node["label"]), {}))
            continue
        elif kind == "library" and not node.get("path"):
            packaged = _installed_resource(node["label"]) if node["label"].casefold().endswith(".resource") else None
            if packaged:
                node.update(places.place(packaged[1], 1) or {})
                node["package"] = packaged[0]
            else:
                node.update(places.library(node["label"]) or {})
            continue
        else:
            continue
        if line:
            node["line"] = line


def _calls(children, user_definitions, places):
    entries = []
    for child in children.values():
        entry = {"name": child["name"], "count": child["count"], "kind": child["kind"]}
        key = _keyword_key(child["name"])
        if child["kind"] == "user" and key in user_definitions:
            entry["path"], entry["line"] = user_definitions[key]
        elif child["kind"] == "technical" and key in places.keywords:
            entry.update(places.keywords[key])
        entries.append(entry)
    return entries


def _setting_entries(settings, kind, nodes, importers, usage, places, package_nodes=()):
    entries = []
    for setting in settings:
        name = str(setting.get("name", ""))
        base = os.path.basename(name.replace("\\", "/").replace("${/}", "/")).casefold()
        node = next((item for item in nodes if item["label"].casefold() in (base, base + ".py")), None)
        counted = usage.get(kind, {}).get(_setting_usage_key(name, kind), {})
        entry = {"name": name, "count": counted.get("count", 0)}
        if setting.get("args"):
            entry["args"] = [str(arg) for arg in setting["args"]]
        packaged = None if node or kind != "resources" else _installed_resource(name)
        if packaged:
            # A Python package that ships resource files: RobotCode resolves them, so they count as a library.
            package, source = packaged
            entry["package"] = package
            entry.update(places.place(source, 1) or {})
            holder = next((item for item in package_nodes if item["id"] == "l:" + name.casefold()), None)
            entry["files"] = sorted(importers.get(holder["id"], ())) if holder else []
        elif node:
            entry["files"] = sorted(importers.get(node["id"], ()))
            entry.update({key: node[key] for key in ("path", "line", "external", "site") if node.get(key)})
        if kind == "libraries" and not (entry.get("path") or entry.get("site")):
            entry.update(places.library(name) or {})
        entries.append(entry)
    return entries


def _executions(result, root):
    """Robot Framework run artifacts (log, report, output.xml) found in the project, with their results."""
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for execution in getattr(result, "executions", []):
        status = str(execution.get("status", "")).upper()
        if status in counts:
            counts[status] += 1
    generated = sorted(run["generated"] for run in getattr(result, "execution_runs", []) if run.get("generated"))
    artifacts = []
    for artifact in getattr(result, "artifacts", []):
        relative = _relative_path(artifact.get("path", ""), root)
        if relative.startswith("../") or os.path.isabs(relative):
            continue
        artifacts.append({"path": relative, "type": artifact.get("type", "")})
    return {
        "total": len(getattr(result, "executions", [])), "pass": counts["PASS"], "fail": counts["FAIL"],
        "skip": counts["SKIP"], "runs": len(getattr(result, "execution_runs", [])),
        "last_run": generated[-1] if generated else "",
        "artifacts": sorted(artifacts, key=lambda item: item["path"].lower()),
    }


def _inventory(result, root, architecture, places):
    lines = places.lines
    usage_counts, keyword_calls, test_calls, _, _ = _keyword_usage_data(result)
    nodes = architecture["nodes"]
    importers = {}
    for edge in architecture["edges"]:
        if edge["from"].startswith("f:"):
            importers.setdefault(edge["to"], set()).add(edge["from"][2:])

    user_definitions = {}
    for item in result.files:
        if item.get("type") == "keywords" and item.get("keyword_type") == "user" and item.get("file"):
            relative = _relative_path(item["file"], root)
            for name in item.get("values", []):
                user_definitions.setdefault(_keyword_key(name), (relative, lines.find(relative, "keywords", name)))

    test_tags = {}
    for tag, entries in getattr(result, "tag_tests", {}).items():
        for entry in entries:
            test_tags.setdefault((entry["file"], entry["test"]), []).append(tag)

    suites, keywords, technical, variables = [], [], [], []
    for item in result.files:
        kind, file = item.get("type"), item.get("file")
        if kind == "suite" and file:
            relative = _relative_path(file, root)
            tests = []
            for name in item.get("tests", []):
                children = test_calls.get(_test_usage_key(file, name), {})
                tests.append({
                    "name": name, "line": lines.find(relative, "tests", name),
                    "tags": sorted(test_tags.get((file, name), ())),
                    "calls": _calls(children, user_definitions, places),
                })
            suites.append({"name": item.get("name") or os.path.basename(relative), "path": relative,
                           "type": item.get("suite_type", "generic"), "tests": tests})
        elif kind == "keywords" and item.get("keyword_type") == "user" and file:
            relative = _relative_path(file, root)
            for name in item.get("values", []):
                key = _keyword_key(name)
                children = keyword_calls.get((key, file)) or keyword_calls.get(key, {})
                keywords.append({
                    "name": name, "path": relative, "line": lines.find(relative, "keywords", name),
                    "uses": usage_counts.get(key, 0),
                    "calls": _calls(children, user_definitions, places),
                })
        elif kind == "keywords" and item.get("keyword_type") == "technical":
            group = {"library": item.get("library") or os.path.basename(str(file or "")),
                     "keywords": [{"name": name, "uses": usage_counts.get(_keyword_key(name), 0),
                                   **places.keywords.get(_keyword_key(name), {})}
                                  for name in item.get("values", [])]}
            group.update(places.library(file) or {})
            technical.append(group)
        elif kind == "variables" and file:
            relative = _relative_path(file, root)
            for text in item.get("values", []):
                name, _, value = str(text).partition(" = ")
                variables.append({"name": name, "value": value, "path": relative,
                                  "line": lines.find(relative, "variables", name)})

    tags = []
    for tag, count in sorted(getattr(result, "tags", {}).items()):
        tests = [{"name": entry["test"], "path": _relative_path(entry["file"], root),
                  "line": lines.find(_relative_path(entry["file"], root), "tests", entry["test"])}
                 for entry in getattr(result, "tag_tests", {}).get(tag, ())]
        tags.append({"name": tag, "count": count, "tests": tests})

    libraries = _setting_entries(result.libraries, "libraries",
                                 [node for node in nodes if node["kind"] == "library"],
                                 importers, result.settings_usage, places)
    resources = _setting_entries(result.resources, "resources",
                                 [node for node in nodes if node["kind"] == "resource"],
                                 importers, result.settings_usage, places,
                                 [node for node in nodes if node["kind"] == "library"])
    libraries += [entry for entry in resources if entry.get("package")]
    resources = [entry for entry in resources if not entry.get("package")]
    executions = _executions(result, root)
    return {
        "summary": {
            "libraries": len(libraries), "resources": len(resources), "tests": sum(len(suite["tests"]) for suite in suites),
            "keywords": len(keywords), "technical": sum(len(group["keywords"]) for group in technical),
            "variables": len(variables), "tags": len(tags), "executions": executions["total"],
        },
        "libraries": libraries, "resources": resources, "suites": suites, "keywords": keywords,
        "technical": technical, "variables": variables, "tags": tags, "executions": executions,
    }


def export_graphs(result, path, scanned_path):
    _, keyword_calls, test_calls, _, _ = _keyword_usage_data(result)
    repository = _repository_data(scanned_path, path, result, keyword_calls, test_calls, graphs_only=True)
    root = os.path.abspath(scanned_path)
    places = _Places(result, root, _call_sites(root, [item["path"] for item in repository["files"]]))
    architecture = repository["architecture"]
    _locate_nodes(architecture, None, places)
    files = {}
    for item in repository["files"]:
        _locate_nodes(item["graph"], item["path"], places)
        files[item["path"]] = item["graph"]
    Path(path).write_text(json.dumps({
        "architecture": architecture,
        "files": files,
        "inventory": _inventory(result, root, architecture, places),
        "external": sorted(places.external),
        "truncated": repository["truncated"],
    }, ensure_ascii=False), encoding="utf-8")
