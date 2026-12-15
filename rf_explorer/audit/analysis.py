"""Robocop integration and recommendation data for audit reports."""

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from .secrets import KINDS, SENSITIVE_KINDS, find_secrets


def default_robocop_config_path():
    if os.name == "nt":
        config_root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        config_root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_root / "rf-explorer" / "robocop.toml"


def write_robocop_report(path, project, lint, config=None):
    root = Path(project).resolve()
    config_path = (root / Path(config).expanduser()).resolve() if config else None
    Path(path).write_text(json.dumps({
        "format": "rf-explorer-robocop-v1",
        "project": str(root),
        "config": str(config_path) if config_path and config_path.is_file() else None,
        "status": lint["status"],
        "message": lint["message"],
        "findings": lint["findings"],
    }, ensure_ascii=False), encoding="utf-8")


def project_robocop_config(project):
    """The project's own Robocop configuration (robocop.toml or [tool.robocop] in pyproject.toml), if any."""
    root = Path(project)
    candidate = root / "robocop.toml"
    if candidate.is_file():
        return candidate
    pyproject = root / "pyproject.toml"
    try:
        if pyproject.is_file() and "[tool.robocop" in pyproject.read_text(encoding="utf-8"):
            return pyproject
    except OSError:
        pass
    return None


def robocop_config_info(project, create_global=False):
    """Where Robocop's configuration lives for a project; optionally create the personal file from the template."""
    global_path = default_robocop_config_path()
    created = False
    if create_global and not global_path.is_file():
        from .cli import _bundled_robocop_config_path
        template = _bundled_robocop_config_path()
        if template is None:
            raise ValueError("No bundled Robocop config template was found.")
        global_path.parent.mkdir(parents=True, exist_ok=True)
        global_path.write_bytes(template.read_bytes())
        created = True
    project_config = project_robocop_config(project)
    return {
        "global": str(global_path), "global_exists": global_path.is_file(), "created": created,
        "project": str(project_config) if project_config else None,
    }


def _robocop_version():
    for distribution in ("robotframework-robocop", "robocop"):
        try:
            return importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            continue
    return None


def _robocop_config(root, config):
    """Explicit Robocop config file and a message when it is missing (standard discovery is used then)."""
    if not config:
        return None, ""
    candidate = Path(config).expanduser()
    if not candidate.is_absolute():
        candidate = Path(root) / candidate
    config_path = candidate.resolve()
    if config_path.is_file():
        return config_path, ""
    return None, f"Robocop config file not found: {config_path}; using Robocop's standard configuration discovery."


_ROBOT_SKIPPED_DIRECTORIES = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache",
    ".idea", ".robocop_cache",
}


def _robot_file_hashes(root):
    hashes = {}
    for current, directories, names in os.walk(root):
        directories[:] = [name for name in directories if name not in _ROBOT_SKIPPED_DIRECTORIES]
        for name in names:
            if name.lower().endswith((".robot", ".resource")):
                full_path = os.path.join(current, name)
                try:
                    hashes[full_path] = hashlib.sha1(Path(full_path).read_bytes()).hexdigest()
                except OSError:
                    continue
    return hashes


def run_robocop_tool(path, action, config=None, timeout=300):
    """Apply `robocop check --fix` (safe fixes only) or `robocop format` and list the files that changed."""
    if action not in ("fix", "format"):
        raise ValueError("Robocop action must be fix or format.")
    root = os.path.abspath(path)
    version = _robocop_version()
    if version is None:
        return {"status": "unavailable", "version": None, "changed": [], "message": "Robocop is not installed."}
    config_path, message = _robocop_config(root, config)
    command = [sys.executable, "-m", "robocop"]
    command += ["check", root, "--root", root, "--fix", "--exit-zero", "--silent"] if action == "fix" else [
        "format", root, "--line-ending", "auto"]  # keep each file's own line endings
    if config_path:
        command.extend(["--config", str(config_path)])
    command.append("--no-cache")
    before = _robot_file_hashes(root)
    try:
        process = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        reason = f"exceeded the {timeout}-second time limit" if isinstance(error, subprocess.TimeoutExpired) else "could not start"
        return {"status": "error", "version": version, "changed": [], "message": f"Robocop {reason}."}
    after = _robot_file_hashes(root)
    changed = sorted(
        os.path.relpath(file, root).replace(os.sep, "/")
        for file in set(before) | set(after) if before.get(file) != after.get(file)
    )
    output = ((process.stdout or "") + (process.stderr or "")).strip()[-4000:]
    if process.returncode and not changed:
        return {"status": "error", "version": version, "changed": [], "output": output,
                "message": output.splitlines()[-1] if output else f"Robocop exited with code {process.returncode}."}
    return {"status": "complete", "version": version, "action": action, "changed": changed,
            "output": output, "message": message}


def collect_robocop(path, enabled=True, timeout=180, config=None, log_path=None):
    if not enabled:
        return {"status": "disabled", "version": None, "findings": [], "message": "Robocop analysis disabled."}

    root = os.path.abspath(os.path.dirname(path) if os.path.isfile(path) else path)
    config_path, config_fallback_message = _robocop_config(root, config)
    version = _robocop_version()
    if version is None:
        return {"status": "unavailable", "version": None, "findings": [], "message": "Robocop is not installed."}

    with tempfile.TemporaryDirectory(prefix="rf-explorer-robocop-") as temp_dir:
        output_path = Path(temp_dir) / "findings.json"
        command = [
            sys.executable, "-m", "robocop", "check", root,
            "--root", root,
        ]
        if config_path:
            command.extend(["--config", str(config_path)])
        command.extend([
            "--reports", "json_report",
            "--configure", f"json_report.output_path={output_path}",
            "--cache-dir", str(Path(temp_dir) / "cache"),
            "--exit-zero", "--no-cache",
        ])
        if log_path is None:
            command.append("--silent")
        try:
            process = subprocess.run(
                command,
                cwd=root,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            message = "Robocop could not complete the analysis."
            if isinstance(error, subprocess.TimeoutExpired):
                message = f"Robocop analysis exceeded the {timeout}-second time limit."
            return {"status": "error", "version": version, "findings": [], "message": message}

        if log_path is not None:
            Path(log_path).write_text(
                (process.stdout or "") + (process.stderr or ""), encoding="utf-8",
            )

        if not output_path.is_file():
            return {
                "status": "error", "version": version, "findings": [],
                "message": "Robocop did not produce its JSON findings report.",
                "returncode": process.returncode,
            }

        try:
            raw_findings = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"status": "error", "version": version, "findings": [], "message": "Robocop returned an invalid JSON report."}

    if not isinstance(raw_findings, list):
        return {"status": "error", "version": version, "findings": [], "message": "Robocop returned an unexpected JSON structure."}

    findings = []
    for item in raw_findings:
        source = str(item.get("source", ""))
        if source:
            try:
                source = os.path.relpath(os.path.abspath(source), root).replace(os.sep, "/")
                if source == ".." or source.startswith("../"):
                    source = str(item.get("source", "")).replace("\\", "/")
            except (OSError, ValueError):
                source = source.replace("\\", "/")
        findings.append({
            "severity": str(item.get("severity", "I")).upper(),
            "rule_id": str(item.get("rule_id", "")),
            "rule_name": str(item.get("rule_name", "")),
            "description": str(item.get("description", "")),
            "file": source,
            "line": item.get("line"),
            "column": item.get("column"),
        })
    findings.sort(key=lambda item: (
        {"E": 0, "W": 1, "I": 2}.get(item["severity"], 3),
        item["file"].casefold(),
        item["line"] or 0,
    ))
    return {"status": "complete", "version": version, "findings": findings, "message": config_fallback_message}


def _keyword_lines(absolute_path):
    lines = {}
    try:
        from robot.api import get_model
        model = get_model(absolute_path)
        for section in model.sections:
            if section.__class__.__name__ != "KeywordSection":
                continue
            for keyword in section.body:
                name = getattr(keyword, "name", None)
                line = getattr(keyword, "lineno", None)
                if not name or not line:
                    continue
                key = re.sub(r"[\s_]+", "", str(name)).casefold()
                lines.setdefault(key, line)
    except Exception:
        pass
    return lines


def _keyword_collisions(files, project_root):
    definitions = {}
    line_cache = {}
    for item in files:
        if item.get("type") != "keywords" or item.get("keyword_type") != "user":
            continue
        source_path = str(item.get("file", ""))
        file_path = source_path
        try:
            absolute_path = os.path.abspath(file_path)
            file_path = os.path.relpath(absolute_path, project_root).replace(os.sep, "/")
        except (OSError, ValueError):
            absolute_path = file_path
            file_path = file_path.replace("\\", "/")
        if absolute_path not in line_cache:
            line_cache[absolute_path] = _keyword_lines(absolute_path)
        for name in item.get("values", []):
            key = re.sub(r"[\s_]+", "", str(name)).casefold()
            group = definitions.setdefault(key, {"name": str(name), "definitions": set()})
            group["definitions"].add((file_path, line_cache[absolute_path].get(key)))
    return [
        {
            "name": item["name"],
            "files": sorted({path for path, _ in item["definitions"]}),
            "definitions": [
                {"path": path, "line": line}
                for path, line in sorted(item["definitions"], key=lambda definition: (definition[0], definition[1] or 0))
            ],
        }
        for item in definitions.values()
        if len({path for path, _ in item["definitions"]}) > 1
    ]


def _robot_source_signals(root):
    absolute_xpath_lines = 0
    sleep_calls = 0
    if not root or not os.path.isdir(root):
        return absolute_xpath_lines, sleep_calls
    for current, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name.casefold() not in {
            ".git", ".venv", "venv", "results", "output", "outputs", "__pycache__",
        }]
        for name in files:
            if not name.casefold().endswith((".robot", ".resource")):
                continue
            try:
                with open(os.path.join(current, name), encoding="utf-8") as handle:
                    for line in handle:
                        if re.search(r"(?i)\bxpath\s*[:=]\s*/", line):
                            absolute_xpath_lines += 1
                        if re.search(r"(?i)(?:^|\s)Sleep\s+\d+(?:\.\d+)?", line):
                            sleep_calls += 1
            except (OSError, UnicodeError):
                continue
    return absolute_xpath_lines, sleep_calls


def _keyword_key(name):
    return re.sub(r"[\s_]+", "", str(name or "")).casefold()


def _unused_keywords(files, project_root):
    """User keywords never called, directly or through a `resource.Keyword` prefix, except by themselves."""
    used = set()
    for item in files:
        if item.get("type") != "keyword_usage" or not item.get("name"):
            continue
        caller = _keyword_key(item.get("user_keyword"))
        parts = str(item["name"]).split(".")
        used.update(
            key for key in (_keyword_key(".".join(parts[start:])) for start in range(len(parts)))
            if key and key != caller
        )
    defined, unused, line_cache = False, set(), {}
    for item in files:
        if item.get("type") != "keywords" or item.get("keyword_type") != "user":
            continue
        absolute_path = os.path.abspath(str(item.get("file", "")))
        path = _relative_path(absolute_path, project_root)
        for name in item.get("values", []):
            defined = True
            key = _keyword_key(name)
            if key in used:
                continue
            if absolute_path not in line_cache:
                line_cache[absolute_path] = _keyword_lines(absolute_path)
            unused.add((path, line_cache[absolute_path].get(key), str(name)))
    return defined, [
        {"path": path, "line": line, "name": name}
        for path, line, name in sorted(unused, key=lambda entry: (entry[0], entry[1] or 0, entry[2]))
    ]


def _unused_keyword_recommendation(defined, unused, copy):
    files = len({item["path"] for item in unused})
    if unused:
        evidence = copy["unused_found"].format(count=len(unused), files=files)
    else:
        evidence = copy["unused_none"] if defined else copy["unused_empty"]
    details = [{
        "label": copy["unused_group"],
        "locations": [
            {"path": item["path"], "line": item["line"],
             "label": f"{item['path']}:{item['line']} · {item['name']}" if item["line"] else f"{item['path']} · {item['name']}"}
            for item in unused
        ],
    }] if unused else []
    spec = (
        copy["phases"][1], copy["unused_title"], copy["medium"] if unused else copy["review"],
        evidence, copy["unused_action"], copy["detected"],
    )
    return spec, details


def _relative_path(path, root):
    try:
        return os.path.relpath(os.path.abspath(str(path)), root).replace(os.sep, "/")
    except (OSError, ValueError):
        return str(path).replace("\\", "/")


def _secret_recommendation(secrets, copy, french):
    labels = copy["secret_kinds"]
    counts = Counter(item["kind"] for item in secrets)
    sensitive = sum(count for kind, count in counts.items() if kind in SENSITIVE_KINDS)
    files = len({item["path"] for item in secrets})
    if secrets:
        breakdown = ", ".join(f"{counts[kind]} {labels[kind].casefold()}" for kind in KINDS if counts[kind])
        evidence = copy["secret_found"].format(count=len(secrets), files=files, breakdown=breakdown)
    else:
        evidence = copy["secret_none"]
    details = [
        {"label": labels[kind], "locations": [
            {"path": item["path"], "line": item["line"],
             "label": f"{item['path']}:{item['line']}" + (f" · {item['name']}" if item["name"] else "")}
            for item in secrets if item["kind"] == kind
        ]}
        for kind in KINDS if counts[kind]
    ]
    spec = (
        copy["phases"][0], copy["secret_title"], copy["high"] if sensitive else copy["medium"],
        evidence, copy["secret_action"], copy["detected"],
    )
    return spec, details


def _recommendation(phase, title, priority, evidence, action, source):
    return {
        "phase": phase,
        "title": title,
        "priority": priority,
        "evidence": evidence,
        "action": action,
        "source": source,
    }


def build_analysis(result, robocop, architecture, project_root, language="en"):
    french = str(language).casefold().startswith("fr")
    copy = {
        "en": {
            "phases": ("Initialization", "Static analysis and root cause", "Optimization and industrialization", "Innovation"),
            "high": "High", "medium": "Medium", "review": "Review", "detected": "Automated audit",
            "manual": "Recommendation to validate", "tags": "tests tagged", "untagged": "tests without tags",
            "suite_files": "Test suites",
            "unused_title": "Remove unused user keywords",
            "unused_found": "{count} user keyword(s) defined but never called, in {files} file(s).",
            "unused_none": "No unused user keywords detected.",
            "unused_empty": "No user keywords were scanned.",
            "unused_group": "Unused user keywords",
            "unused_action": (
                "Delete or archive each keyword after checking git history and confirming it is not called "
                "dynamically (Run Keyword with a variable name) or from suites outside this repository."
            ),
            "secret_title": "Remove hard-coded secrets and credentials",
            "secret_found": "{count} hard-coded credential(s) in {files} file(s): {breakdown}.",
            "secret_none": "No hard-coded credentials detected by the static heuristic.",
            "secret_action": (
                "Move credentials to environment variables, CI/CD secrets, or a secrets manager; rotate any exposed "
                "value and purge it from version history.\n"
                "Matched values are never shown; review each location. "
                "Excel and CSV datasets are not scanned."
            ),
            "secret_kinds": {
                "password": "Passwords", "api_key": "API keys", "private_key": "Private keys", "secret": "Secrets",
                "token": "Tokens", "url_credentials": "Credentials in URLs", "username": "Usernames",
            },
            "metrics": ("Robocop findings", "Errors", "Orphan resources", "Duplicate keyword names", "Unresolved imports", "Warnings", "Info"),
            "metric_help": (
                "Total Robocop findings. Click to inspect the complete findings table.",
                "Robocop errors. Click to filter the findings table to errors.",
                "Resource files with no in-repository importers. Click to inspect their paths.",
                "Keyword names defined in multiple files. Click to inspect each definition.",
                "Imports that could not be resolved. Click to inspect the importing files.",
                "Robocop warnings. Click to filter the findings table to warnings.",
                "Robocop informational findings. Click to filter the findings table to info.",
            ),
        },
        "fr": {
            "phases": ("Initialisation", "Analyse statique et root cause", "Optimisation et industrialisation", "Innovation"),
            "high": "Élevée", "medium": "Moyenne", "review": "À confirmer", "detected": "Audit automatisé",
            "manual": "Préconisation à valider", "tags": "tests tagués", "untagged": "tests sans tag",
            "suite_files": "Suites de tests",
            "unused_title": "Supprimer les keywords utilisateur inutilisés",
            "unused_found": "{count} keyword(s) utilisateur défini(s) mais jamais appelé(s), dans {files} fichier(s).",
            "unused_none": "Aucun keyword utilisateur inutilisé détecté.",
            "unused_empty": "Aucun keyword utilisateur analysé.",
            "unused_group": "Keywords utilisateur inutilisés",
            "unused_action": (
                "Supprimer ou archiver chaque keyword après vérification de l’historique git et confirmation "
                "qu’il n’est pas appelé dynamiquement (Run Keyword avec un nom en variable) ni depuis des suites "
                "extérieures au dépôt."
            ),
            "secret_title": "Retirer les secrets et identifiants en clair",
            "secret_found": "{count} identifiant(s) en clair dans {files} fichier(s) : {breakdown}.",
            "secret_none": "Aucun identifiant en clair détecté par l’heuristique statique.",
            "secret_action": (
                "Déplacer les identifiants vers des variables d’environnement, des secrets CI/CD ou un coffre-fort ; "
                "renouveler toute valeur exposée et la purger de l’historique.\n"
                "Les valeurs détectées ne sont jamais "
                "affichées ; vérifier chaque emplacement. Les jeux de données Excel et CSV ne sont pas analysés."
            ),
            "secret_kinds": {
                "password": "Mots de passe", "api_key": "Clés d’API", "private_key": "Clés privées", "secret": "Secrets",
                "token": "Jetons", "url_credentials": "Identifiants dans des URL", "username": "Noms d’utilisateur",
            },
            "metrics": ("Constats Robocop", "Erreurs", "Resources orphelines", "Noms de keywords en doublon", "Imports non résolus", "Avertissements", "Informations"),
            "metric_help": (
                "Total des constats Robocop. Cliquer pour afficher le tableau complet.",
                "Erreurs Robocop. Cliquer pour filtrer le tableau sur les erreurs.",
                "Resources sans importeur dans le dépôt. Cliquer pour voir leurs chemins.",
                "Noms de keywords définis dans plusieurs fichiers. Cliquer pour voir les définitions.",
                "Imports non résolus. Cliquer pour voir les fichiers concernés.",
                "Avertissements Robocop. Cliquer pour filtrer le tableau.",
                "Informations Robocop. Cliquer pour filtrer le tableau.",
            ),
        },
    }["fr" if french else "en"]

    files = getattr(result, "files", [])
    findings = robocop.get("findings", [])
    severities = Counter(item.get("severity", "I") for item in findings)
    rules = Counter((item.get("rule_id", ""), item.get("rule_name", ""), item.get("severity", "I")) for item in findings)
    rule_summary = [
        {"rule_id": rule_id, "rule_name": rule_name, "severity": severity, "count": count}
        for (rule_id, rule_name, severity), count in rules.most_common()
    ]
    architecture = architecture or {}
    architecture_summary = architecture.get("summary", {})
    orphan_count = int(architecture_summary.get("orphan", 0))
    unresolved_nodes = [node for node in architecture.get("nodes", []) if node.get("kind") == "unresolved"]
    unresolved_count = len(unresolved_nodes)
    unused_link_count = architecture_summary.get("unused", 0)
    collision_groups = _keyword_collisions(files, project_root)
    summary = getattr(result, "summary", {})
    test_count = int(summary.get("tests", 0))
    tagged_tests = set()
    for entries in getattr(result, "tag_tests", {}).values():
        for entry in entries:
            if isinstance(entry, dict) and entry.get("test"):
                tagged_tests.add((entry.get("file", ""), entry["test"]))
            elif entry:
                tagged_tests.add(str(entry))
    tagged_count = min(test_count, len(tagged_tests))
    untagged_count = max(0, test_count - tagged_count)
    resources = getattr(result, "resources", [])
    variables_count = int(summary.get("variables", 0))
    xpath_count, sleep_count = _robot_source_signals(project_root)
    executions = getattr(result, "executions", [])
    failed_count = sum(str(item.get("status", "")).upper() in ("FAIL", "FAILED") for item in executions)
    ddt_count = sum(
        "ddt" in (item.get("suite_types") or [item.get("suite_type")])
        for item in files if item.get("type") == "suite"
    )
    report_status = robocop.get("status", "unavailable")

    complete = report_status == "complete"
    metrics = [
        {"label": copy["metrics"][0], "value": len(findings) if complete else "—", "tone": "risk" if findings else "good", "help": copy["metric_help"][0], "action": "findings"},
        {"label": copy["metrics"][1], "value": severities["E"] if complete else "—", "tone": "risk" if severities["E"] else "good", "help": copy["metric_help"][1], "action": "findings", "severity": "E"},
        {"label": copy["metrics"][2], "value": orphan_count, "tone": "risk" if orphan_count else "good", "help": copy["metric_help"][2], "action": "orphan-resources"},
        {"label": copy["metrics"][3], "value": len(collision_groups), "tone": "risk" if collision_groups else "good", "help": copy["metric_help"][3], "action": "duplicate-keywords"},
        {"label": copy["metrics"][4], "value": unresolved_count, "tone": "risk" if unresolved_count else "good", "help": copy["metric_help"][4], "action": "imports-paths"},
        {"label": copy["metrics"][5], "value": severities["W"] if complete else "—", "tone": "risk" if severities["W"] else "good", "help": copy["metric_help"][5], "action": "findings", "severity": "W"},
        {"label": copy["metrics"][6], "value": severities["I"] if complete else "—", "tone": "neutral", "help": copy["metric_help"][6], "action": "findings", "severity": "I"},
    ]

    if french:
        recommendation_specs = [
            (copy["phases"][0], "Fiabiliser les imports et chemins", copy["high"] if unresolved_count else copy["medium"], f"{unresolved_count} import(s) non résolu(s), {unused_link_count} lien(s) inutilisé(s) détectés." if unresolved_count or unused_link_count else "Aucun import non résolu ni lien inutilisé signalé par la cartographie.", "Corriger les chemins invalides, vérifier les liens signalés et centraliser les imports réutilisés.", copy["detected"]),
            (copy["phases"][0], "Éliminer les définitions de keywords en doublon", copy["high"] if collision_groups else copy["medium"], f"{len(collision_groups)} nom(s) de keyword défini(s) dans plusieurs fichiers." if collision_groups else "Aucune collision de nom entre fichiers détectée.", "Choisir une définition de référence, mutualiser le keyword et supprimer les variantes redondantes après vérification des appels.", copy["detected"]),
            (copy["phases"][0], "Renforcer la traçabilité Xray et le classement des tests", copy["high"] if untagged_count else copy["medium"], f"{tagged_count}/{test_count} {copy['tags']} ; {untagged_count} {copy['untagged']}." if test_count else "Aucun test recensé par le scan.", "Aligner les noms sur Xray, ajouter les clés Xray et définir des tags fonctionnels et d’exécution (TNR, Sanity, Smoke, Regression).", copy["detected"]),
            (copy["phases"][0], "Centraliser variables et documentation projet", copy["review"], f"{variables_count} variable(s) et {len(resources)} resource(s) recensées.", "Regrouper les variables partagées dans une ressource dédiée, documenter prérequis, configuration, arborescence et commandes dans le README.", copy["manual"]),
            (copy["phases"][1], "Traiter les constats Robocop par sévérité", copy["high"] if severities["E"] else copy["medium"] if severities["W"] else copy["review"], f"{severities['E']} erreur(s), {severities['W']} avertissement(s), {severities['I']} information(s) ; version {robocop.get('version') or 'inconnue'}." if report_status == "complete" else robocop.get("message", "Robocop non disponible."), "Corriger d’abord les erreurs et avertissements récurrents, puis traiter le formatage et les règles de lisibilité. Ne pas appliquer les autofix sans revue.", "Robocop" if report_status == "complete" else copy["manual"]),
            (copy["phases"][1], "Réduire les XPath absolus", copy["high"] if xpath_count else copy["medium"], f"{xpath_count} ligne(s) contenant un XPath absolu repérée(s) par heuristique." if xpath_count else "Aucun XPath absolu repéré par l’heuristique statique.", "Privilégier id, name, data-testid, CSS ou des XPath courts et stables ; vérifier chaque locator dans le navigateur.", copy["detected"]),
            (copy["phases"][1], "Stabiliser les attentes et investiguer les échecs", copy["medium"] if sleep_count or failed_count else copy["review"], f"{sleep_count} appel(s) Sleep repéré(s), {failed_count} échec(s) dans les résultats d’exécution disponibles.", "Remplacer les pauses fixes par des attentes sur l’état de la page ; rejouer les échecs un par un en mode debug. L’analyse statique ne suffit pas à qualifier un test de flaky.", copy["detected"] if sleep_count or failed_count else copy["manual"]),
            (copy["phases"][1], "Sécuriser les jeux de données DataDriver", copy["medium"] if ddt_count else copy["review"], f"{ddt_count} suite(s) DataDriver / template recensée(s).", "Centraliser et versionner les jeux de données, séparer les valeurs par environnement et documenter les colonnes obligatoires.", copy["detected"]),
            (copy["phases"][2], "Réduire le temps de cycle sans fragiliser les suites", copy["review"], f"{test_count} tests répartis sur {summary.get('suites', 0)} suite(s).", "Mesurer les durées, cibler les timeouts excessifs et évaluer Pabot uniquement pour les suites indépendantes, avec isolation des données et ressources.", copy["manual"]),
            (copy["phases"][3], "Étudier le self-healing comme expérimentation contrôlée", copy["review"], "Aucun indicateur statique ne permet de confirmer la pertinence du self-healing.", "Prototyper sur quelques locators instables, conserver une validation humaine des changements et mesurer faux positifs, taux de réparation et dérive du DOM.", copy["manual"]),
        ]
    else:
        recommendation_specs = [
            (copy["phases"][0], "Stabilize imports and resource paths", copy["high"] if unresolved_count else copy["medium"], f"{unresolved_count} unresolved import(s), {unused_link_count} unused link(s) detected." if unresolved_count or unused_link_count else "No unresolved imports or unused links reported by the architecture map.", "Fix invalid paths, review flagged links, and centralize shared imports.", copy["detected"]),
            (copy["phases"][0], "Remove duplicate keyword definitions", copy["high"] if collision_groups else copy["medium"], f"{len(collision_groups)} keyword name(s) are defined in multiple files." if collision_groups else "No cross-file keyword-name collisions detected.", "Select a canonical implementation, consolidate reuse, and remove redundant variants after checking call sites.", copy["detected"]),
            (copy["phases"][0], "Improve Xray traceability and test grouping", copy["high"] if untagged_count else copy["medium"], f"{tagged_count}/{test_count} {copy['tags']}; {untagged_count} {copy['untagged']}." if test_count else "No tests found by the audit.", "Align test names with Xray, add Xray keys, and define functional and execution tags (TNR, Sanity, Smoke, Regression).", copy["detected"]),
            (copy["phases"][0], "Centralize variables and project documentation", copy["review"], f"{variables_count} variable(s) and {len(resources)} resource(s) found.", "Move shared variables into a dedicated resource and make the README document prerequisites, configuration, repository layout, and execution commands.", copy["manual"]),
            (copy["phases"][1], "Prioritize Robocop findings by severity", copy["high"] if severities["E"] else copy["medium"] if severities["W"] else copy["review"], f"{severities['E']} error(s), {severities['W']} warning(s), {severities['I']} info finding(s); version {robocop.get('version') or 'unknown'}." if report_status == "complete" else robocop.get("message", "Robocop unavailable."), "Fix errors and recurring warnings first, then address formatting and readability. Review automated fixes before applying them.", "Robocop" if report_status == "complete" else copy["manual"]),
            (copy["phases"][1], "Reduce absolute XPath usage", copy["high"] if xpath_count else copy["medium"], f"{xpath_count} line(s) containing an absolute XPath found by a heuristic." if xpath_count else "No absolute XPath detected by the static heuristic.", "Prefer id, name, data-testid, CSS, or short stable XPath selectors; validate each locator in the browser.", copy["detected"]),
            (copy["phases"][1], "Stabilize waits and investigate failures", copy["medium"] if sleep_count or failed_count else copy["review"], f"{sleep_count} Sleep call(s) detected; {failed_count} failure(s) in available execution results.", "Replace fixed sleeps with state-based waits and debug failures one at a time. Static analysis alone cannot classify flaky tests.", copy["detected"] if sleep_count or failed_count else copy["manual"]),
            (copy["phases"][1], "Harden DataDriver test data", copy["medium"] if ddt_count else copy["review"], f"{ddt_count} DataDriver/template suite(s) found.", "Centralize and version datasets, separate environment-specific values, and document required columns.", copy["detected"]),
            (copy["phases"][2], "Reduce cycle time without destabilizing suites", copy["review"], f"{test_count} tests across {summary.get('suites', 0)} suite(s).", "Measure durations, review excessive timeouts, and evaluate Pabot only for independent suites with isolated data and resources.", copy["manual"]),
            (copy["phases"][3], "Evaluate self-healing as a controlled experiment", copy["review"], "Static indicators cannot determine whether self-healing is appropriate.", "Prototype on a small set of unstable locators, require human review of changes, and measure false positives, repair rate, and DOM drift.", copy["manual"]),
        ]

    secrets = find_secrets(project_root)
    secret_spec, secret_details = _secret_recommendation(secrets, copy, french)
    recommendation_specs.insert(4, secret_spec)
    unused_defined, unused_keywords = _unused_keywords(files, project_root)
    unused_spec, unused_keyword_details = _unused_keyword_recommendation(unused_defined, unused_keywords, copy)
    recommendation_specs.insert(6, unused_spec)
    recommendations = [_recommendation(*item) for item in recommendation_specs]
    recommendations[0]["anchor"] = "imports-paths"
    recommendations[1]["anchor"] = "duplicate-keywords"
    recommendations[4]["anchor"] = "secrets"
    recommendations[6]["anchor"] = "unused-keywords"

    architecture_nodes = {node.get("id"): node for node in architecture.get("nodes", [])}
    unresolved_details = []
    for node in unresolved_nodes:
        importers = sorted({
            edge["from"][2:]
            for edge in architecture.get("edges", [])
            if edge.get("to") == node["id"] and str(edge.get("from", "")).startswith("f:")
        })
        if importers:
            unresolved_details.append({
                "label": str(node.get("label", node.get("title", "Unresolved import"))),
                "locations": [{"path": path, "label": path} for path in importers],
            })

    orphan_paths = sorted({
        node["path"] for node in architecture.get("nodes", [])
        if node.get("path") and "orphan" in node.get("flags", [])
    })
    orphan_details = ([{"label": copy["metrics"][2], "locations": [
        {"path": path, "label": path} for path in orphan_paths
    ]}] if orphan_paths else [])
    unused_details = {}
    for edge in architecture.get("edges", []):
        if edge.get("flag") != "unused":
            continue
        source = str(edge.get("from", ""))
        target = architecture_nodes.get(edge.get("to"), {})
        if source.startswith("f:"):
            label = str(target.get("label", "Unused import"))
            unused_details.setdefault(label, []).append({"path": source[2:], "label": source[2:]})
    unused_details = [
        {"label": label, "locations": locations}
        for label, locations in sorted(unused_details.items())
    ]

    duplicate_details = [
        {"label": group["name"], "locations": [
            {"path": definition["path"], "line": definition["line"],
             "label": f"{definition['path']}:{definition['line']}" if definition["line"] else definition["path"]}
            for definition in group["definitions"]
        ]}
        for group in collision_groups
    ]
    centralization_details = []
    variable_paths = sorted({
        os.path.relpath(os.path.abspath(str(item.get("file", ""))), project_root).replace(os.sep, "/")
        for item in files
        if item.get("type") == "variables" and item.get("file")
    })
    if variable_paths:
        centralization_details.append({
            "label": "Variable declarations" if not french else "Déclarations de variables",
            "locations": [{"path": path, "label": path} for path in variable_paths],
        })
    resource_paths = sorted({
        str(node["path"]).replace("\\", "/")
        for node in architecture.get("nodes", [])
        if node.get("kind") == "resource" and node.get("path")
    })
    if resource_paths:
        centralization_details.append({
            "label": "Resource files" if not french else "Fichiers resource",
            "locations": [{"path": path, "label": path} for path in resource_paths],
        })
    readme_candidates = sorted(
        name for name in os.listdir(project_root)
        if name.casefold() == "readme.md"
    ) if os.path.isdir(project_root) else []
    if readme_candidates:
        readme_path = readme_candidates[0]
        centralization_details.append({
            "label": "Project documentation" if not french else "Documentation du projet",
            "locations": [{"path": readme_path, "label": readme_path}],
        })
    recommendations[0]["details"] = unresolved_details + unused_details
    suite_paths = sorted({
        _relative_path(item["file"], project_root) for item in files
        if item.get("type") == "suite" and item.get("file")
    })
    recommendations[1]["details"] = duplicate_details
    recommendations[2]["details"] = [{
        "label": copy["suite_files"],
        "locations": [{"path": path, "label": path} for path in suite_paths],
    }] if suite_paths else []
    recommendations[3]["details"] = centralization_details
    recommendations[4]["details"] = secret_details
    recommendations[6]["details"] = unused_keyword_details
    if french:
        orphan_evidence = (f"{orphan_count} resource(s) sans importeur détecté dans le dépôt."
                           if orphan_count else "Aucune ressource orpheline détectée.")
        orphan_action = "Vérifier les usages externes ou dynamiques avant de retirer une ressource."
    else:
        orphan_evidence = (f"{orphan_count} resource(s) with no importer found in the repository."
                           if orphan_count else "No orphan resources detected.")
        orphan_action = "Check for external or dynamic usage before removing a resource."
    orphan_recommendation = _recommendation(
        copy["phases"][0], copy["metrics"][2], copy["medium"] if orphan_count else copy["review"],
        orphan_evidence, orphan_action, copy["detected"],
    )
    recommendations.insert(0, {**orphan_recommendation, "anchor": "orphan-resources", "details": orphan_details})
    phases = [
        {"title": phase, "items": [item for item in recommendations if item["phase"] == phase]}
        for phase in copy["phases"]
    ]
    return {
        "status": report_status,
        "version": robocop.get("version"),
        "message": robocop.get("message", ""),
        "findings": findings,
        "severity_counts": {"E": severities["E"], "W": severities["W"], "I": severities["I"]},
        "rule_summary": rule_summary,
        "metrics": metrics,
        "orphan_count": orphan_count,
        "unresolved_imports": unresolved_details,
        "orphan_resources": orphan_details,
        "duplicate_keywords": duplicate_details,
        "phases": phases,
        "recommendation_count": len(recommendations),
    }