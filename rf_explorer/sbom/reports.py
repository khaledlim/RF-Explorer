"""Offline HTML, Excel and machine-readable exports."""

from __future__ import annotations

import json
import re
from collections import Counter
from html import escape
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from rf_explorer.report_theme import THEME_BUTTON, THEME_SCRIPT, THEME_STYLE

from .i18n import DEFAULT_LANGUAGE, ENGLISH, LANGUAGES, attributes, bilingual, extra_audit_summaries


def _licenses(component: dict) -> str:
    values = []
    for entry in component.get("licenses", []):
        license_info = entry.get("license", {})
        values.append(entry.get("expression") or license_info.get("id")
                      or license_info.get("name") or "Non renseignée")
    return " ; ".join(values) or "Non renseignée"


def _severity(vulnerability: dict) -> str:
    info = vulnerability.get("severity") or {}
    level = info.get("level") or "UNKNOWN"
    if level == "UNKNOWN":
        return "Inconnue"
    label = level.capitalize()
    return f"{label} ({info['score']:.1f})" if info.get("score") is not None else label


SEVERITY_ORDER = ("Critical", "High", "Medium", "Low")
LATEST_MARK = "(latest)"


def _severity_label(text: str) -> str:
    label = text.split(" (")[0]
    return label if label in SEVERITY_ORDER else "Unknown"


def _severity_rank(text: str) -> int:
    label = _severity_label(text)
    return SEVERITY_ORDER.index(label) if label in SEVERITY_ORDER else len(SEVERITY_ORDER)


def _cells(row: list, headers: list[str] | None = None, description: int = -1, severity: int = -1,
           attrs: str = "") -> str:
    cells = []
    for index, value in enumerate(row):
        text = str(value)
        content = (bilingual(text) if text in ENGLISH else escape(text).replace("\n", "<br>"))
        if index == severity:
            content = f'<span class="severity sev-{_severity_label(text).lower()}">{content}</span>'
        if LATEST_MARK in text:
            content = content.replace(escape(LATEST_MARK), '<span class="latest-note">'
                                      + bilingual("dernière", "latest") + "</span>")
        if index == description and len(text) > 160:
            preview = escape(text[:140].rsplit(" ", 1)[0])
            content = (
                '<details class="description"><summary>' + preview
                + '… <span class="read-more">' + bilingual("(Lire la suite)")
                + '</span></summary><p>' + content + "</p></details>"
            )
        label = (
            f' data-label="{escape(ENGLISH.get(headers[index], headers[index]), quote=True)}"'
            f' {attributes(headers[index], prefix="label-")}'
        ) if headers else ""
        cells.append(f"<td{label}>{content}</td>")
    return "<tr" + (f" {attrs}" if attrs else "") + ">" + "".join(cells) + "</tr>"


def _table(headers: list[str], rows: list[list], identifier: str,
           description: int = -1, responsive: bool = False, severity: int = -1,
           sortable: dict[int, str] | None = None, row_attrs: list[str] | None = None) -> str:
    css_class = ' class="vulnerability-table"' if responsive else ""
    attrs = row_attrs or [""] * len(rows)
    sortable = sortable or {}
    return (
        f'<div class="table-wrap"><table{css_class}><thead><tr>'
        + "".join(
            (f'<th id="{sortable[index]}" class="sortable">{bilingual(header)} <span class="sort-indicator">&#8597;</span></th>'
             if index in sortable else f"<th>{bilingual(header)}</th>")
            for index, header in enumerate(headers)
        )
        + f'</tr></thead><tbody id="{identifier}">'
        + "".join(_cells(row, headers, description, severity, attr) for row, attr in zip(rows, attrs))
        + "</tbody></table></div>"
    )


def _fix_label(version: str, latest: str | None) -> str:
    """Mark a fixed version that is the newest release on PyPI."""
    try:
        is_latest = latest is not None and Version(version) == Version(latest)
    except InvalidVersion:
        is_latest = False
    return f"{version} {LATEST_MARK}" if is_latest else version


def _audit_rows(components: list[dict], audit: dict | None) -> tuple[list[list], list[list]]:
    by_name = {}
    if audit is not None:
        for entry in audit["dependencies"]:
            key = (canonicalize_name(entry["name"]), entry.get("version", ""))
            by_name[key] = entry
    findings = []
    coverage = []
    for component in components:
        name, version = component["name"], component.get("version", "")
        entry = by_name.get((canonicalize_name(name), version))
        latest = entry.get("latest_version") if entry else None
        reason = ""
        unique = {}
        if entry is None:
            status = "Non évalué"
            reason = "Audit non demandé" if audit is None else "Absent des résultats d'audit"
        elif entry.get("skip_reason"):
            status, reason = "Non évalué", entry["skip_reason"]
        else:
            for vulnerability in entry.get("vulns", []):
                identifier = vulnerability["id"]
                if identifier not in unique:
                    unique[identifier] = dict(vulnerability)
                else:
                    for key in ("aliases", "fix_versions"):
                        unique[identifier][key] = sorted(
                            set(unique[identifier].get(key, [])) | set(vulnerability.get(key, []))
                        )
            status = "Vulnérabilités détectées" if unique else "Aucun avis connu détecté"
        coverage.append([name, version, status, reason, len(unique)])
        for vulnerability in unique.values():
            findings.append([
                name, version, vulnerability["id"], "\n".join(vulnerability.get("aliases", [])),
                _severity(vulnerability),
                "\n".join(_fix_label(v, latest) for v in vulnerability.get("fix_versions", []))
                or "Aucune version indiquée",
                vulnerability.get("description", ""),
                "PyPI / OSV" if (vulnerability.get("severity") or {}).get("source") else "PyPI",
            ])
    return findings, coverage


def _excel(path: Path, sheets: list[tuple[str, list[str], list[list]]]) -> None:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for index, (title, headers, rows) in enumerate(sheets):
        sheet = workbook.create_sheet(ENGLISH.get(title, title))
        sheet.append([ENGLISH.get(h, h) for h in headers])
        for row in rows:
            sheet.append([ENGLISH.get(v, v) if isinstance(v, str) else v for v in row])
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="17345C")
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = min(
                65, max(18, max(len(str(cell.value or "")) for cell in column) + 2)
            )
        if rows:
            table = Table(displayName=f"SBOM{index}", ref=sheet.dimensions)
            table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
            sheet.add_table(table)
    workbook.save(path)


def _impact_section(impact: list[dict] | None) -> str:
    if impact is None:
        content = bilingual("Analyse non effectuée. Générez le rapport avec --audit.",
                            "Impact analysis not performed. Generate the report with --audit.")
    elif not impact:
        content = bilingual("Aucun avis à analyser.", "No advisories to analyze.")
    else:
        statuses = {
            "conflict": "Nouveau conflit déclaré", "no_conflict": "Aucun nouveau conflit déclaré",
            "no_fix": "Aucun correctif indiqué", "not_found": "Version introuvable sur PyPI",
            "no_files": "Aucun fichier non retiré sur PyPI", "release_unknown": "Métadonnées PyPI indisponibles",
            "invalid_version": "Version cible invalide", "python_conflict": "Version de Python incompatible",
            "environment_unknown": "Métadonnées de l'environnement indisponibles ou incohérentes",
            "incomplete": "Analyse des contraintes incomplète",
        }
        notice = bilingual(
            "Chaque cible est vérifiée séparément, sans installation, à partir des contraintes Python "
            "déclarées dans l'environnement complet et des métadonnées PyPI. Les extras, la résolution "
            "Conda, la compatibilité des fichiers et les tests d'exécution ne sont pas vérifiés.",
            "Each target is checked separately, without installing anything, using declared Python "
            "requirements from the full environment and PyPI metadata. Extras, Conda resolution, "
            "distribution file compatibility, and runtime behavior are not checked.",
            key="impact-notice",
        )
        headers = ["Composant", "Version installée", "Version cible", "Avis associés", "Statut",
                   "Blocages", "Conflits existants"]
        rows = [
            [row["name"], row["installed"], _fix_label(row["target"], row.get("latest_version")) if row["target"] else "—",
             "\n".join(row["advisories"]),
             statuses[row["status"]], "\n".join(row["new"]) or row.get("python") or "—",
             "\n".join(row["existing"]) or "—"]
            for row in impact if row["status"] != "no_conflict" or row["existing"]
        ]
        content = f'<p class="notice">{notice}</p>'
        if rows:
            content += _table(headers, rows, "impact-rows")
        else:
            content += bilingual("Aucun problème d'impact détecté.", "No remediation issues detected.")
    return (f'<section id="remediation-impact"><h2>{bilingual("Impact des mises à jour")}</h2>'
            f'{content}</section>')


def write_reports(bom: dict, audit: dict | None, output_dir: Path, formats: list[str], *,
                  impact: list[dict] | None = None) -> list[Path]:
    if not formats or set(formats) - {"html", "excel", "json"}:
        raise ValueError("Select formats from html, excel, json")
    output_dir.mkdir(parents=True, exist_ok=True)
    components = sorted(bom.get("components", []), key=lambda c: c["name"].casefold())
    versions_by_name: dict[str, set[str]] = {}
    for component in components:
        if component.get("version"):
            versions_by_name.setdefault(canonicalize_name(component["name"]), set()).add(component["version"])
    conflicts = "; ".join(
        f"{name} ({', '.join(sorted(versions))})"
        for name, versions in sorted(versions_by_name.items()) if len(versions) > 1
    )
    project = bom.get("metadata", {}).get("component", {})
    title = f'{project.get("name", "Python environment")} {project.get("version", "")}'.strip()
    names = {c["bom-ref"]: f'{c["name"]} {c.get("version", "")}'.strip() for c in components}
    if project.get("bom-ref"):
        names[project["bom-ref"]] = title
    graph = {d["ref"]: d.get("dependsOn", []) for d in bom.get("dependencies", [])}
    inventory = [
        [c["name"], c.get("version", ""), c.get("type", ""), _licenses(c),
         c.get("description", ""), c.get("purl", ""),
         "\n".join(names.get(ref, ref) for ref in graph.get(c["bom-ref"], []))]
        for c in components
    ]
    edges = [[names.get(ref, ref), names.get(target, target), ref, target]
             for ref, targets in graph.items() for target in targets]
    findings, coverage = _audit_rows(components, audit)
    evaluated = sum(row[2] != "Non évalué" for row in coverage)
    affected = sum(row[4] > 0 for row in coverage)
    audit_summary = (
        f"{evaluated}/{len(components)} composants évalués : {affected} avec avis connus, "
        f"{evaluated - affected} sans avis connu détecté, "
        f"{len(components) - evaluated} non évalués. {len(findings)} avis distincts par composant."
    )
    if audit is None:
        audit_summary = "Analyse des vulnérabilités non effectuée. Utilisez --audit. " + audit_summary
    else:
        metadata = audit.get("metadata", {})
        audit_summary += (
            f" Source : {metadata.get('service', 'PyPI')} via pip-audit "
            f"{metadata.get('tool_version', '')}. Date UTC : {metadata.get('completed_at', 'Non renseignée')}."
        )
        if metadata.get("latest_unavailable"):
            audit_summary += (
                " Dernière version PyPI non lue pour : " + ", ".join(metadata["latest_unavailable"]) + "."
            )
    notice = (
        "L'inventaire reflète les paquets installés dans le périmètre choisi, y compris les outils "
        "présents dans un venv complet. Les licences sont déclaratives. L'audit recherche les avis "
        "connus sur les dépendances, pas les failles du code applicatif. Une absence d'avis ne "
        "garantit pas l'absence de faille. Les sévérités proviennent d'OSV (score CVSS v4/v3 "
        "ou niveau GitHub Advisory) ; « Inconnue » signifie qu'aucune sévérité n'est publiée. "
        "Les avis de même identifiant pour un composant sont regroupés."
    )
    english_summary = (
        f"{evaluated}/{len(components)} components evaluated: {affected} with known advisories, "
        f"{evaluated - affected} with no known advisory detected, "
        f"{len(components) - evaluated} not evaluated. {len(findings)} distinct component/advisory matches."
    )
    if audit is None:
        english_summary = "Vulnerability analysis not performed. Use --audit. " + english_summary
    else:
        metadata = audit.get("metadata", {})
        english_summary += (
            f" Source: {metadata.get('service', 'PyPI')} via pip-audit "
            f"{metadata.get('tool_version', '')}. UTC date: {metadata.get('completed_at', 'Not provided')}."
        )
        if metadata.get("latest_unavailable"):
            english_summary += " Latest PyPI version not retrieved for: " + ", ".join(metadata["latest_unavailable"]) + "."
    english_notice = (
        "The inventory reflects installed packages within the selected scope, including tools "
        "in a full environment. Licenses are declared metadata. The audit checks known dependency "
        "advisories, not application code vulnerabilities. No known advisory does not guarantee "
        "the absence of vulnerabilities. Severities come from OSV (CVSS v4/v3 score or GitHub "
        "Advisory level); Unknown means no severity is published. Duplicate "
        "advisory identifiers for the same component are grouped. Package metadata and advisory "
        "descriptions are shown in their original language."
    )
    notice += " Les métadonnées et descriptions des avis restent dans leur langue d'origine."
    inventory_headers = ["Composant", "Version", "Type", "Licences déclarées",
                         "Description", "PURL", "Dépendances"]
    finding_headers = ["Composant", "Version installée", "Avis", "CVE / alias", "Sévérité",
                       "Versions corrigées", "Description", "Source"]
    coverage_headers = ["Composant", "Version", "Statut", "Raison", "Nombre d'avis"]
    paths = []
    if "json" in formats:
        path = output_dir / "sbom.cdx.json"
        path.write_text(json.dumps(bom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        paths.append(path)
        if audit is not None:
            path = output_dir / "vulnerabilities.json"
            path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            paths.append(path)
    if "excel" in formats:
        path = output_dir / "sbom-report.xlsx"
        _excel(path, [
            ("Synthèse", ["Propriété", "Valeur"], [
                ["Projet", title], ["Format", f'CycloneDX {bom.get("specVersion", "")}'],
                ["Composants", len(components)], ["Relations de dépendance", len(edges)],
                ["Audit", english_summary], ["Périmètre", english_notice],
            ] + ([["Multiple installed versions", conflicts]] if conflicts else [])),
            ("Composants", inventory_headers, inventory),
            ("Dépendances", ["Composant source", "Dépendance cible", "Référence source", "Référence cible"], edges),
            ("Vulnérabilités", finding_headers, findings),
            ("Couverture audit", coverage_headers, coverage),
        ])
        paths.append(path)
    if "html" in formats:
        counts = Counter(row[3] for row in inventory)
        options = "".join(
            f'<option value="{escape(value, quote=True)}">{escape(value)} ({count})</option>'
            for value, count in sorted(counts.items())
        )
        inventory_html = []
        for row in inventory:
            detail = (
                "<details><summary>" + bilingual("Détails") + "</summary>"
                f"<p>{escape(row[4])}</p><p>PURL : {escape(row[5])}</p>"
                "<p>" + bilingual("Dépendances") + " : "
                + (escape(row[6]).replace("\n", "<br>") if row[6] else bilingual("Aucune déclarée"))
                + "</p></details>"
            )
            inventory_html.append(
                f'<tr data-license="{escape(row[3], quote=True)}">'
                + "".join(
                    f'<td title="{escape(str(value), quote=True)}">{bilingual(str(value)) if value == "Non renseignée" else escape(str(value))}</td>'
                    for value in row[:4]
                )
                + f"<td>{detail}</td></tr>"
            )
        severity_counts = Counter(_severity_label(row[4]) for row in findings)
        severity_totals = " · ".join(
            f'<button type="button" class="severity severity-filter sev-{label.lower()}" '
            f'data-severity-rank="{rank}" aria-pressed="false">{severity_counts[label]} {label}</button>'
            for rank, label in enumerate(SEVERITY_ORDER + ("Unknown",))
            if label in SEVERITY_ORDER or severity_counts[label]
        )
        findings_sorted = sorted(findings, key=lambda row: (row[0].casefold(), row[2].casefold()))
        finding_attrs = [
            f'data-component="{escape(row[0], quote=True)}" data-rank="{_severity_rank(row[4])}" '
            f'data-order="{escape((row[0] + " " + row[2]).casefold(), quote=True)}"'
            for row in findings_sorted
        ]
        component_options = "".join(
            f'<option value="{escape(name, quote=True)}">{escape(name)}</option>'
            for name in sorted({row[0] for row in findings}, key=str.casefold)
        )
        values = {
            "TITLE": escape(title), "NOTICE": bilingual(notice, english_notice, key="inventory-notice"),
            "VERSION_CONFLICTS": ('<p class="notice">' + bilingual(
                f"Plusieurs versions installées : {conflicts}.", f"Multiple installed versions: {conflicts}."
            ) + "</p>") if conflicts else "",
            "REPORT_HEADING": bilingual("Nomenclature logicielle (SBOM)", "Software Bill of Materials (SBOM)"),
            "SUMMARY": bilingual(audit_summary, english_summary, extra=extra_audit_summaries({
                "evaluated": evaluated, "total": len(components), "affected": affected,
                "clear": evaluated - affected, "skipped": len(components) - evaluated,
                "findings": len(findings),
            }, audit)),
            "COUNT": str(len(components)), "EDGES": str(len(edges)),
            "SPEC": escape(str(bom.get("specVersion", ""))), "OPTIONS": options,
            "INVENTORY": "".join(inventory_html),
            "SEVERITY_TOTALS": (" — " + severity_totals) if severity_totals else "",
            "COMPONENT_OPTIONS": component_options,
            "VULNERABILITIES": _table(finding_headers, findings_sorted, "vulnerability-rows", 6, True,
                                      severity=4, sortable={0: "component-sort", 4: "severity-sort"},
                                      row_attrs=finding_attrs),
            "IMPACT": _impact_section(impact),
            "LANGUAGES": "\n".join(
                f'<button type="button" class="lang-option{" selected" if lang == DEFAULT_LANGUAGE else ""}" '
                f'data-lang="{lang}" lang="{lang}" aria-pressed="{str(lang == DEFAULT_LANGUAGE).lower()}">{lang}</button>'
                for lang in LANGUAGES
            ),
            "LANGUAGE_LABEL": attributes("Langue", "Language", prefix="title-"),
            "ALL_LICENSES": attributes("Toutes les licences", "All licenses"),
            "ALL_COMPONENTS": attributes("Tous les composants", "All components"),
            "COMPONENT_COUNT": attributes("composants affichés", "components displayed"),
            "ADVISORY_COUNT": attributes("avis affichés", "advisories displayed"),
        }
        html = re.sub(
            r">([^<>]+)<",
            lambda m: ">" + (
                bilingual(m.group(1).strip()) if m.group(1).strip() in ENGLISH else m.group(1)
            ) + "<", HTML,
        )
        for french in ("Nom, version, licence, PURL…", "Composant, CVE, avis…"):
            html = html.replace(
                f'placeholder="{french}"',
                f'placeholder="{ENGLISH[french]}" {attributes(french, prefix="placeholder-")}',
            )
        # One-pass substitution prevents metadata from being interpreted as template syntax.
        html = re.sub(r"@@([A-Z_]+)@@", lambda m: values[m.group(1)], html)
        path = output_dir / "sbom-report.html"
        path.write_text(html, encoding="utf-8")
        paths.append(path)
    return paths


HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Software Bill of Materials (SBOM) - @@TITLE@@</title>
<style>
body{font:16px system-ui,sans-serif;margin:32px;color:#17263b;background:#f5f7fb}
main{max-width:1400px;margin:auto}h1,h2{color:#17345c}
.report-header{display:flex;align-items:center;gap:16px}
.lang-selector{margin-left:auto;position:relative;align-self:center}
.lang-button{border:none;background:none;font-size:26px;cursor:pointer}
.lang-menu{display:none;position:absolute;right:0;top:100%;min-width:90px;padding:6px 0;background:white;border:1px solid #dbe2ea;border-radius:12px;box-shadow:0 10px 18px rgba(0,0,0,.08);z-index:10}
.lang-menu.open{display:block}
.lang-option{display:block;width:100%;border:0;background:none;text-align:left;font:inherit;padding:6px 16px;color:#9ca3af;cursor:pointer}
.lang-option:hover,.lang-option:focus-visible{background:#f3f4f6}
.lang-option.selected{color:#1f2937;font-weight:700}
.cards{display:flex;gap:16px;flex-wrap:wrap}.card{background:white;padding:20px;border-radius:10px}
.notice{padding:16px;background:#fff2ce;border-left:4px solid #c38a00}
.filters{display:flex;gap:12px;flex-wrap:wrap;margin:24px 0}
input,select{font:inherit;padding:10px;max-width:100%;box-sizing:border-box}
.table-wrap{max-width:100%;overflow-x:auto}table{width:100%;border-collapse:collapse;background:white}
th,td{padding:12px;text-align:left;border-bottom:1px solid #dde3ed;vertical-align:top;overflow-wrap:anywhere}
th{background:#17345c;color:white}td:first-child{font-weight:600}
summary{cursor:pointer}details p{line-height:1.6}
.vulnerability-table{table-layout:fixed;width:100%;font-size:14px;line-height:1.55}
.vulnerability-table th,.vulnerability-table td{padding:12px 10px;overflow-wrap:break-word}
.vulnerability-table th{overflow-wrap:normal;hyphens:auto}
.vulnerability-table th:nth-child(1){width:11%}
.vulnerability-table th:nth-child(2){width:8%}
.vulnerability-table th:nth-child(3){width:12%}
.vulnerability-table th:nth-child(4){width:14%}
.vulnerability-table th:nth-child(5){width:8%}
.vulnerability-table th:nth-child(6){width:8%}
.vulnerability-table th:nth-child(7){width:31%}
.vulnerability-table th:nth-child(8){width:8%}
tbody tr:nth-child(even){background:#f1f5fa}tbody tr:hover{background:#e9f0fa}
.description .read-more{color:#2159a0;font:inherit}.description[open] .read-more{display:none}
.severity{font-weight:600}.severity::before{content:"\\25CF";margin-right:6px;font-size:.8em}.sev-critical{color:#b91c1c}.sev-high{color:#c2410c}.sev-medium{color:#b45309}.sev-low{color:#1d4ed8}.sev-unknown{color:#6b7280}
.severity-filter{font:inherit;font-weight:600;background:transparent;border:1px solid transparent;border-radius:4px;padding:2px 4px;cursor:pointer}
.severity-filter:hover{background:#e9f0fa}
.severity-filter[aria-pressed="true"]{border-color:currentColor;background:white;text-decoration:underline}
.severity-filter:focus-visible{outline:2px solid #2159a0;outline-offset:2px}
.sort-indicator{font-size:.7em;opacity:.85}
.latest-note{display:inline-block;margin-left:6px;padding:2px 10px;border-radius:999px;background:#fff3a3;border:1px solid #e6c84a;color:#5c4a00;font-size:12px;font-weight:600;line-height:1.4;vertical-align:middle;white-space:nowrap}
table.inventory{table-layout:fixed;width:100%}
table.inventory th,table.inventory td{box-sizing:border-box;padding:12px 10px}
table.inventory th{overflow-wrap:normal}
table.inventory th:nth-child(1){width:17%}
table.inventory th:nth-child(2){width:6%}
table.inventory th:nth-child(3){width:6%}
table.inventory th:nth-child(4){width:37%}
table.inventory th:nth-child(-n+3),table.inventory td:nth-child(-n+3){white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
table.inventory th:nth-child(4),table.inventory td:nth-child(4),
table.inventory th:nth-child(5),table.inventory td:nth-child(5){white-space:normal;overflow-wrap:anywhere}
[hidden]{display:none!important}
@media screen and (max-width:540px){body{margin:16px}}
@media print{.filters{display:none}body{margin:0;background:white}th{color:black;background:#eee}}
</style>""" + THEME_STYLE + """</head><body><main>
<header class="report-header"><h1>@@REPORT_HEADING@@</h1>
<div class="lang-selector">
""" + THEME_BUTTON + """
<button class="lang-button" id="language" type="button" title="Language" @@LANGUAGE_LABEL@@ aria-label="Language" aria-expanded="false" aria-controls="lang-menu">&#127760;</button>
<div id="lang-menu" class="lang-menu">
@@LANGUAGES@@
</div></div></header>""" + THEME_SCRIPT + """<h2>@@TITLE@@</h2>
<div class="cards"><div class="card"><strong>@@COUNT@@</strong> <span>composants</span></div>
<div class="card"><strong>@@EDGES@@</strong> <span>relations de dépendance</span></div>
<div class="card">CycloneDX @@SPEC@@</div></div>
<p class="notice">@@NOTICE@@</p>
@@VERSION_CONFLICTS@@
<p>Source : inventaire CycloneDX. Rapport autonome, sans ressources externes.</p>
<h2>Inventaire des composants</h2>
<div class="filters"><label><span>Recherche</span> <input id="search" type="search" placeholder="Nom, version, licence, PURL…"></label>
<label><span>Licence</span> <select id="license"><option value="" @@ALL_LICENSES@@>All licenses</option>@@OPTIONS@@</select></label>
<button id="reset" type="button">Réinitialiser</button></div>
<p role="status" aria-live="polite"><span id="count"></span> <span @@COMPONENT_COUNT@@>components displayed</span></p>
<div class="table-wrap"><table class="inventory"><thead><tr><th>Composant</th><th>Version</th><th>Type</th>
<th>Licences déclarées</th><th>Description et dépendances</th></tr></thead>
<tbody id="component-rows">@@INVENTORY@@</tbody></table></div>
<section id="vulnerabilities"><h2>Analyse des vulnérabilités</h2>
<p class="notice">@@SUMMARY@@</p>
<div class="filters"><label><span>Rechercher un avis</span> <input id="vulnerability-search" type="search" placeholder="Composant, CVE, avis…"></label>
<label><span>Composant</span> <select id="vulnerability-component"><option value="" @@ALL_COMPONENTS@@>All components</option>@@COMPONENT_OPTIONS@@</select></label></div>
<p role="status" aria-live="polite"><span id="vulnerability-count"><strong id="vulnerability-numbers"></strong> <span id="vulnerability-label" @@ADVISORY_COUNT@@>advisories displayed</span></span>@@SEVERITY_TOTALS@@</p>
@@VULNERABILITIES@@
</section>
@@IMPACT@@
<noscript>Les filtres nécessitent JavaScript ; les tableaux restent consultables.</noscript>
</main><script>
const language=document.getElementById('language');
const search=document.getElementById('search'),license=document.getElementById('license');
const rows=[...document.querySelectorAll('#component-rows tr')];
function filter(){let count=0;const q=search.value.toLocaleLowerCase().trim();
for(const row of rows){row.hidden=!(row.textContent.toLocaleLowerCase().includes(q)&&(!license.value||row.dataset.license===license.value));if(!row.hidden)count++;}
document.getElementById('count').textContent=`${count} / ${rows.length}`;}
search.addEventListener('input',filter);license.addEventListener('change',filter);
document.getElementById('reset').addEventListener('click',()=>{search.value='';license.value='';filter();});filter();
const vs=document.getElementById('vulnerability-search'),vc=document.getElementById('vulnerability-component');
const vbody=document.getElementById('vulnerability-rows'),vr=[...vbody.querySelectorAll('tr')];
const severityFilters=[...document.querySelectorAll('.severity-filter')];
let severityRank='';
function filterVulnerabilities(){let count=0;const q=vs.value.toLocaleLowerCase().trim();
for(const row of vr){row.hidden=!(row.textContent.toLocaleLowerCase().includes(q)&&(!vc.value||row.dataset.component===vc.value)&&(severityRank===''||row.dataset.rank===severityRank));if(!row.hidden)count++;}
document.getElementById('vulnerability-numbers').textContent=`${count} / ${vr.length}`;}
for(const button of severityFilters)button.addEventListener('click',()=>{
severityRank=severityRank===button.dataset.severityRank?'':button.dataset.severityRank;
for(const filterButton of severityFilters)filterButton.setAttribute('aria-pressed',String(filterButton.dataset.severityRank===severityRank));
filterVulnerabilities();
});
vs.addEventListener('input',filterVulnerabilities);vc.addEventListener('change',filterVulnerabilities);filterVulnerabilities();
function bindSort(id,compare){
const header=document.getElementById(id),indicator=header.querySelector('.sort-indicator');
header.style.cursor='pointer';
header.addEventListener('click',()=>{
const direction=header.dataset.direction==='1'?-1:1;
for(const other of document.querySelectorAll('.sortable'))if(other!==header){other.dataset.direction='0';other.querySelector('.sort-indicator').innerHTML='&#8597;';}
header.dataset.direction=String(direction);
indicator.innerHTML=direction===1?'&#9660;':'&#9650;';
for(const row of [...vr].sort((a,b)=>compare(a,b)*direction))vbody.appendChild(row);});}
bindSort('severity-sort',(a,b)=>(Number(a.dataset.rank)-Number(b.dataset.rank))||a.dataset.order.localeCompare(b.dataset.order));
bindSort('component-sort',(a,b)=>a.dataset.order.localeCompare(b.dataset.order));
function setLanguage(lang){
document.documentElement.lang=lang;
const translated=(element,prefix='')=>element.getAttribute(`data-${prefix}${lang}`)??element.getAttribute(`data-${prefix}en`);
for(const element of document.querySelectorAll('[data-en][data-fr]'))element.textContent=translated(element);
for(const element of document.querySelectorAll('[data-label-en]'))element.dataset.label=translated(element,'label-');
for(const element of document.querySelectorAll('[data-placeholder-en]'))element.placeholder=translated(element,'placeholder-');
language.title=translated(language,'title-');
language.setAttribute('aria-label',language.title);
for(const option of document.querySelectorAll('.lang-option')){
const selected=option.dataset.lang===lang;
option.classList.toggle('selected',selected);
option.setAttribute('aria-pressed',String(selected));
}
closeLanguageMenu();
filter();filterVulnerabilities();
}
const languageMenu=document.getElementById('lang-menu');
function closeLanguageMenu(){
languageMenu.classList.remove('open');language.setAttribute('aria-expanded','false');
}
language.addEventListener('click',()=>{
const open=languageMenu.classList.toggle('open');language.setAttribute('aria-expanded',String(open));
});
for(const option of document.querySelectorAll('.lang-option'))option.addEventListener('click',()=>{
setLanguage(option.dataset.lang);language.focus();
});
document.addEventListener('click',event=>{if(!event.target.closest('.lang-selector'))closeLanguageMenu();});
document.addEventListener('keydown',event=>{
if(event.key==='Escape'&&languageMenu.classList.contains('open')){closeLanguageMenu();language.focus();}
});
setLanguage('en');
</script></body></html>
"""
