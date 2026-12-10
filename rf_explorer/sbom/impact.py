"""Static, one-package-at-a-time remediation checks for the HTML report."""

from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from .core import PYPI_URL, ReportError, run

SNAPSHOT = """\
import importlib.metadata as md, json, os, platform, sys
v = sys.implementation.version
release = '' if v.releaselevel == 'final' else v.releaselevel[0] + str(v.serial)
print(json.dumps({
    'markers': dict(implementation_name=sys.implementation.name,
        implementation_version=f'{v.major}.{v.minor}.{v.micro}{release}',
        os_name=os.name, platform_machine=platform.machine(),
        platform_release=platform.release(), platform_system=platform.system(),
        platform_version=platform.version(), sys_platform=sys.platform,
        platform_python_implementation=platform.python_implementation(),
        python_full_version=platform.python_version(),
        python_version='.'.join(platform.python_version_tuple()[:2]), extra=''),
    'packages': [(d.metadata['Name'], d.version, d.requires or []) for d in md.distributions()],
}))
"""


def _release(name: str, version: str, timeout: int) -> tuple[str, dict]:
    url = f"{PYPI_URL}{quote(name, safe='')}/{quote(version, safe='')}/json"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.load(response)
    except HTTPError as error:
        return ("not_found" if error.code == 404 else "release_unknown"), {}
    except (OSError, ValueError):
        return "release_unknown", {}
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict) or not isinstance(data.get("urls"), list):
        return "release_unknown", {}
    if not any(not file.get("yanked") for file in data["urls"]):
        return "no_files", {}
    return "", info


def _version_key(raw: str) -> Version | str:
    try:
        return Version(raw)
    except InvalidVersion:
        return raw


def _requirement_key(raw: str) -> Requirement | str:
    try:
        return Requirement(raw)
    except InvalidRequirement:
        return raw


def _issues(owner: str, requirements: list[str], versions: dict[str, str], markers: dict[str, str],
            ambiguous: set[str], only: str | None = None) -> tuple[set[str], bool]:
    issues = set()
    incomplete = False
    for raw in requirements:
        try:
            req = Requirement(raw)
            name = canonicalize_name(req.name)
            if only is not None and name != only:
                continue
            if req.marker and not req.marker.evaluate(markers):
                continue
            version = versions.get(name)
            if req.url or name in ambiguous:
                incomplete = True
            elif version is None or not req.specifier.contains(version, prereleases=True):
                found = version if version is not None else "—"
                issues.add(f"{owner}: {req.name}{req.specifier} [{found}]")
        except (InvalidRequirement, InvalidVersion):
            incomplete = True
    return issues, incomplete


def analyze_impact(audit: dict, python: Path, timeout: int) -> list[dict]:
    rows = []
    for entry in sorted(audit.get("dependencies", []), key=lambda entry: entry["name"].casefold()):
        targets: dict[Version | str, tuple[str, set[str]]] = {}
        for advisory in entry.get("vulns", []):
            for target in advisory.get("fix_versions") or [""]:
                targets.setdefault(_version_key(target), (target, set()))[1].add(advisory["id"])
        for target, advisories in targets.values():
            rows.append(dict(name=entry["name"], installed=entry["version"], target=target,
                             latest_version=entry.get("latest_version"),
                             advisories=sorted(advisories), status="" if target else "no_fix",
                             new=[], existing=[]))
    if not any(row["target"] for row in rows):
        return rows
    try:
        process = run([str(python), "-I", "-B", "-c", SNAPSHOT], timeout)
        if process.returncode:
            raise ReportError("Could not read installed package metadata")
        snapshot = json.loads(process.stdout)
    except (ReportError, ValueError):
        for row in rows:
            if row["target"]:
                row["status"] = "environment_unknown"
        return rows

    records: dict[str, dict[tuple[Version | str, frozenset[Requirement | str]],
                            tuple[str, str, list[str]]]] = {}
    markers = snapshot["markers"]
    for display, version, requirements in snapshot["packages"]:
        if display and version:
            name = canonicalize_name(display)
            key = (_version_key(version), frozenset(map(_requirement_key, requirements)))
            records.setdefault(name, {}).setdefault(key, (f"{display} {version}", version, requirements))
    installed = {name: next(iter(candidates.values())) for name, candidates in records.items()}
    ambiguous = {name for name, candidates in records.items() if len(candidates) > 1}
    versions = {name: record[1] for name, record in installed.items()}

    public = {canonicalize_name(entry["name"]) for entry in audit["dependencies"]
              if entry.get("latest_version")}

    def evaluate(row: dict) -> None:
        target = row["target"]
        if not target:
            return
        name = canonicalize_name(row["name"])
        try:
            Version(target)
            if name not in versions or Version(versions[name]) != Version(row["installed"]) or name in ambiguous:
                row["status"] = "environment_unknown"
                return
        except InvalidVersion:
            row["status"] = "invalid_version"
            return
        if name not in public or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            row["status"] = "release_unknown"
            return
        status, info = _release(name, target, min(timeout, 10))
        if status:
            row["status"] = status
            return
        try:
            python_spec = SpecifierSet(info.get("requires_python") or "")
            if not python_spec.contains(markers["python_full_version"], prereleases=True):
                row["status"] = "python_conflict"
                row["python"] = f'{python_spec} [{markers["python_full_version"]}]'
                return
        except InvalidSpecifier:
            row["status"] = "release_unknown"
            return

        proposed = {**versions, name: target}
        before, partial_before = _issues(row["name"], installed[name][2], versions, markers, ambiguous)
        after, partial_after = _issues(row["name"], info.get("requires_dist") or [], proposed, markers, ambiguous)
        for consumer, (label, _, requirements) in installed.items():
            if consumer == name:
                continue
            old, old_partial = _issues(label, requirements, versions, markers, ambiguous, only=name)
            new, new_partial = _issues(label, requirements, proposed, markers, ambiguous, only=name)
            if consumer in ambiguous and any(
                _issues(label, candidate, versions, markers, ambiguous, only=name) != (old, old_partial)
                or _issues(label, candidate, proposed, markers, ambiguous, only=name) != (new, new_partial)
                for _, _, candidate in records[consumer].values()
            ):
                partial_before = True
                continue
            before.update(old)
            after.update(new)
            partial_before |= old_partial
            partial_after |= new_partial
        # A constraint already broken before the update is not a new conflict just because the version changed.
        prior_constraints = {issue.rsplit(" [", 1)[0] for issue in before}
        row["new"] = sorted(issue for issue in after if issue.rsplit(" [", 1)[0] not in prior_constraints)
        row["existing"] = sorted(before)
        row["status"] = (
            "conflict" if row["new"] else
            "incomplete" if partial_before or partial_after else "no_conflict"
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(evaluate, rows))
    return rows
