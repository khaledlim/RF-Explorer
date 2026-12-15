"""Collection and optional audit of exact installed package versions."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from packageurl import PackageURL
from packaging.utils import canonicalize_name
from packaging.version import Version

from ..web.interpreters import _executable, _invocation_path

OSV_URL = "https://api.osv.dev/v1/vulns/"
PYPI_URL = "https://pypi.org/pypi/"
SEVERITY_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "NONE")


class ReportError(RuntimeError):
    """Collection or audit failure."""


def run(command: list[str], timeout: int, *, cwd: Path | None = None,
        env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False, cwd=cwd, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ReportError(f"Cannot complete command {command[0]}: {error}") from error


def resolve_python(target: str | Path | None) -> Path:
    if target is None:
        return Path(sys.executable)
    path = Path(target).expanduser()
    if path.is_dir():
        path = _executable(path) or path
    if not path.is_file():
        raise ReportError(f"Interpreter or environment not found: {path.absolute()}")
    return _invocation_path(path)


def environment_name(python: Path) -> str:
    if python.parent.name.casefold() in {"scripts", "bin"}:
        return python.parent.parent.name
    return python.parent.name


_PROVIDERS = r'''
import json, sys
from importlib import metadata
wanted = sys.argv[1].casefold().replace("-", "_")
found = set()
for distribution in metadata.distributions():
    name = distribution.metadata["Name"]
    if not name:
        continue
    tops = {line.strip() for line in (distribution.read_text("top_level.txt") or "").splitlines() if line.strip()}
    for packaged in distribution.files or ():
        first = str(packaged).replace("\\", "/").split("/")[0]
        if first and not first.endswith((".dist-info", ".egg-info", ".data")):
            tops.add(first[:-3] if first.endswith(".py") else first)
    if any(top.casefold().replace("-", "_") == wanted for top in tops):
        found.add(name)
print(json.dumps(sorted(found)))
'''


def library_providers(python: Path, name: str) -> list[str]:
    """Distributions of ``python`` that ship the importable library ``name`` (for example SeleniumLibrary)."""
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
    process = run([str(python), "-E", "-c", _PROVIDERS, name], 120, env=environment)
    try:
        return json.loads(process.stdout.strip().splitlines()[-1]) if process.returncode == 0 else []
    except (ValueError, IndexError):
        return []


def select_library(bom: dict, library: str, python: Path | None = None) -> dict:
    components = bom.get("components", [])
    wanted = canonicalize_name(library)
    matches = [c for c in components if canonicalize_name(c["name"]) == wanted]
    if not matches and python is not None:
        # A library is usually named by what it imports, not by the package that installs it.
        providers = {canonicalize_name(provider) for provider in library_providers(python, library)}
        try:
            from robot.libraries import STDLIBS
            if library in STDLIBS or library.casefold() in {name.casefold() for name in STDLIBS}:
                providers.add("robotframework")
        except ImportError:
            pass
        matches = [c for c in components if canonicalize_name(c["name"]) in providers]
        if len(matches) > 1:
            raise ReportError(f"{library} is provided by several distributions: "
                              + ", ".join(sorted(c["name"] for c in matches)))
    if len(matches) != 1:
        raise ReportError(f"Installed distribution not found or ambiguous: {library}. "
                          "Use the package name, for example robotframework-seleniumlibrary.")
    component = matches[0]
    graph = {d["ref"]: d.get("dependsOn", []) for d in bom.get("dependencies", [])}
    by_ref = {c["bom-ref"]: c for c in components}
    pending = [component["bom-ref"]]
    visited: set[str] = set()
    while pending:
        ref = pending.pop()
        if ref in visited:
            continue
        if ref not in by_ref:
            raise ReportError(f"Dependency missing from SBOM: {ref}")
        visited.add(ref)
        pending.extend(graph.get(ref, []))
    result = dict(bom)
    result["components"] = [c for c in components if c["bom-ref"] in visited]
    result["dependencies"] = [{"ref": r, "dependsOn": graph.get(r, [])} for r in sorted(visited)]
    result["metadata"] = dict(bom.get("metadata", {}))
    result["metadata"]["component"] = dict(component)
    result["metadata"]["component"].pop("bom-ref", None)
    return result


def collect(target: str | Path | None, library: str | None,
            pyproject: str | Path | None, timeout: int) -> dict:
    python = resolve_python(target)
    if library and pyproject:
        raise ReportError("--library and --pyproject cannot be combined")
    if importlib.util.find_spec("cyclonedx_py") is None:
        raise ReportError("CycloneDX is missing. Run: python -m pip install lib-explorer")
    with tempfile.TemporaryDirectory(prefix="sbom-report-") as tmp:
        output = Path(tmp) / "sbom.json"
        command = [sys.executable, "-m", "cyclonedx_py", "environment", str(python),
                   "--spec-version", "1.6", "--output-format", "JSON", "--output-file", str(output)]
        if pyproject:
            project = Path(pyproject).expanduser().resolve()
            if not project.is_file():
                raise ReportError(f"Project metadata not found: {project}")
            command.extend(["--pyproject", str(project)])
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"PYTHONPATH", "PYTHONHOME"}}
        env["PYTHONNOUSERSITE"] = "1"
        process = run(command, timeout, cwd=output.parent, env=env)
        if process.returncode:
            raise ReportError(f"CycloneDX failed:\n{process.stderr or process.stdout}")
        if process.stderr.strip():
            print(process.stderr.strip(), file=sys.stderr)
        bom = json.loads(output.read_text(encoding="utf-8"))
    if library:
        return select_library(bom, library, python)
    if not bom.get("metadata", {}).get("component"):
        bom.setdefault("metadata", {})["component"] = {
            "bom-ref": "environment", "name": environment_name(python), "type": "application",
        }
        bom.setdefault("dependencies", []).append({
            "ref": "environment", "dependsOn": [c["bom-ref"] for c in bom.get("components", [])],
        })
    return bom


def audit_bom(bom: dict, timeout: int) -> dict:
    try:
        tool_version = importlib.metadata.version("pip-audit")
    except importlib.metadata.PackageNotFoundError as error:
        raise ReportError("pip-audit is missing. Run: python -m pip install lib-explorer") from error
    versions_by_name: dict[str, set[str]] = {}
    skipped = []
    for component in bom.get("components", []):
        purl = PackageURL.from_string(component["purl"]) if component.get("purl") else None
        if not purl or purl.type != "pypi" or not purl.version:
            skipped.append({"name": component["name"], "version": component.get("version", ""),
                            "skip_reason": "No versioned PyPI PURL", "vulns": []})
            continue
        name = canonicalize_name(purl.name)
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise ReportError(f"Invalid PyPI name: {name}")
        Version(purl.version)
        versions_by_name.setdefault(name, set()).add(purl.version)
    # Each pip-audit requirements file can pin a distribution only once.
    batches: list[dict[str, str]] = []
    for name, versions in sorted(versions_by_name.items()):
        for index, version in enumerate(sorted(versions)):
            if index == len(batches):
                batches.append({})
            batches[index][name] = version
    entries = []
    for packages in batches:
        with tempfile.TemporaryDirectory(prefix="sbom-audit-") as tmp:
            requirements = Path(tmp) / "requirements.txt"
            output = Path(tmp) / "audit.json"
            requirements.write_text("\n".join(f"{n}=={v}" for n, v in sorted(packages.items())),
                                    encoding="utf-8")
            process = run([sys.executable, "-m", "pip_audit", "-r", str(requirements),
                           "--no-deps", "--disable-pip", "--vulnerability-service", "pypi",
                           "--progress-spinner", "off", "--format", "json", "--output", str(output)], timeout)
            if process.returncode not in (0, 1) or not output.is_file():
                raise ReportError(f"Audit failed:\n{process.stderr or process.stdout}")
            results = json.loads(output.read_text(encoding="utf-8"))["dependencies"]
            actual = {canonicalize_name(e["name"]): e for e in results}
            if len(results) != len(packages) or set(actual) != set(packages):
                raise ReportError("Incomplete audit coverage")
            for name, entry in actual.items():
                if not entry.get("version") and entry.get("skip_reason"):
                    entry["version"] = packages[name]
                if entry.get("version") != packages[name]:
                    raise ReportError(f"Audit version mismatch: {name}")
            if process.returncode == 1 and not any(e.get("vulns") for e in results):
                raise ReportError(f"Audit error:\n{process.stderr}")
            entries.extend(results)
    advisories = [vulnerability for entry in entries for vulnerability in entry.get("vulns", [])]
    enrich_severities(advisories, min(timeout, 20))
    latest = {}
    for entry in entries:
        if entry.get("vulns"):
            name = canonicalize_name(entry["name"])
            if name not in latest:
                latest[name] = fetch_pypi_latest(name, min(timeout, 20))
            entry["latest_version"] = latest[name]
    unavailable = sorted(name for name, version in latest.items() if version is None)
    return {"dependencies": entries + skipped, "metadata": {
        "tool_version": tool_version, "service": "PyPI", "severity_source": "OSV (api.osv.dev)",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "latest_unavailable": unavailable,
    }}


def fetch_osv(identifier: str, timeout: int) -> dict:
    with urllib.request.urlopen(OSV_URL + quote(identifier, safe=""), timeout=timeout) as response:
        return json.load(response)


def fetch_pypi_latest(name: str, timeout: int) -> str | None:
    """Latest release published on PyPI; None when PyPI cannot be reached."""
    try:
        with urllib.request.urlopen(PYPI_URL + quote(name, safe="") + "/json", timeout=timeout) as response:
            return json.load(response)["info"]["version"]
    except (OSError, ValueError, KeyError):
        return None


def cvss_score(vector: str) -> float | None:
    try:
        from cvss import CVSS3, CVSS4
    except ImportError:
        return None
    try:
        if vector.startswith("CVSS:4."):
            return float(CVSS4(vector).base_score)
        if vector.startswith("CVSS:3."):
            return float(CVSS3(vector).base_score)
    except Exception:
        return None
    return None


def severity_level(score: float) -> str:
    if score == 0:
        return "NONE"
    return "LOW" if score < 4 else "MEDIUM" if score < 7 else "HIGH" if score < 9 else "CRITICAL"


def advisory_severity(vulnerability: dict, timeout: int, fetch=fetch_osv, cache: dict | None = None) -> dict:
    """Severity published by OSV for an advisory or its aliases; never inferred from identifiers."""
    cache = {} if cache is None else cache
    identifiers = [vulnerability["id"], *vulnerability.get("aliases", [])]
    # GitHub advisories carry a reviewed level in addition to the CVSS vector.
    identifiers = sorted(dict.fromkeys(i for i in identifiers if re.fullmatch(r"[A-Za-z0-9._:-]+", i)),
                         key=lambda i: (not i.startswith("GHSA-"), i != vulnerability["id"]))
    vector = advisory_level = None
    for identifier in identifiers:
        if identifier not in cache:
            try:
                cache[identifier] = fetch(identifier, timeout)
            except (OSError, ValueError):
                cache[identifier] = {}
        record = cache[identifier]
        scores = {entry.get("type"): entry.get("score") for entry in record.get("severity", [])}
        vector = vector or scores.get("CVSS_V4") or scores.get("CVSS_V3")
        level = str((record.get("database_specific") or {}).get("severity") or "").upper()
        advisory_level = advisory_level or {"MODERATE": "MEDIUM"}.get(level, level if level in SEVERITY_LEVELS else None)
        if vector and advisory_level:
            break
    score = cvss_score(vector) if vector else None
    level = severity_level(score) if score is not None else advisory_level or "UNKNOWN"
    return {"level": level, "score": score, "vector": vector, "source": "OSV" if level != "UNKNOWN" else None}


def enrich_severities(advisories: list[dict], timeout: int, fetch=fetch_osv) -> None:
    cache: dict = {}
    for vulnerability in advisories:
        vulnerability["severity"] = advisory_severity(vulnerability, timeout, fetch, cache)


def generate(target: str | Path | None = None, *, library: str | None = None,
             pyproject: str | Path | None = None, output_dir: str | Path = "reports",
             formats: list[str] | None = None, audit: bool = False, timeout: int = 900) -> list[Path]:
    """Write reports. Audit queries public PyPI advisories only when requested."""
    from .reports import write_reports

    selected = formats if formats is not None else ["html", "excel", "json"]
    if not selected or set(selected) - {"html", "excel", "json"}:
        raise ReportError("Select formats from html, excel, json")
    if timeout <= 0:
        raise ReportError("Timeout must be positive")
    bom = collect(target, library, pyproject, timeout)
    findings = audit_bom(bom, timeout) if audit else None
    impact = None
    if findings is not None and "html" in selected:
        from .impact import analyze_impact

        impact = analyze_impact(findings, resolve_python(target), timeout)
    destination = Path(output_dir).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    return write_reports(bom, findings, destination, selected, impact=impact)
