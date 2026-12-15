import base64
import csv
import datetime
import importlib.metadata
import io
import json
import os
import re
import zipfile
from pathlib import Path
from urllib.parse import quote
from html import escape

from rf_explorer.report_theme import THEME_BUTTON, THEME_SCRIPT, THEME_STYLE

from .i18n import DEFAULT_LANGUAGE, LANGUAGES, TRANSLATIONS
from ..analysis import build_analysis, collect_robocop

try:
    from docx import Document as _load_docx
except ImportError:
    _load_docx = None
try:
    from pptx import Presentation as _load_pptx
except ImportError:
    _load_pptx = None

_PIN_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5M9 3h6M10 3v5l-3 4v2h10v-2l-3-4V3"/></svg>'
_UNPIN_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5M9 3h6M10 3v5l-3 4v2h10v-2l-3-4V3M4 4l16 16"/></svg>'
_CODE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16"/></svg>'


def _goto_button(translations, path=None, name=None, keyword=None, source=None):
    label = escape(translations["open_in_repo"], quote=True)
    attributes = "".join(
        f" data-goto-{attribute}='{escape(str(value), quote=True)}'"
        for attribute, value in (("path", path), ("name", name), ("keyword", keyword), ("source", source))
        if value
    )
    return (
        f"<button type='button' class='goto-code'{attributes} title='{label}' aria-label='{label}' "
        f"data-i18n-title='open_in_repo' data-i18n-aria-label='open_in_repo'>{_CODE_ICON}</button>"
    )


def _t(key):
    return f"<span data-i18n='{key}'>{escape(TRANSLATIONS[DEFAULT_LANGUAGE][key])}</span>"


def _analysis_copy(language):
    if str(language).casefold().startswith("fr"):
        return {
            "tab": "Analyse", "title": "Analyse et plan de préconisations", "subtitle": "Constats automatisés, priorités de remédiation et pistes à valider avec l’équipe.",
            "overview": "Synthèse", "recommendations": "Plan de préconisations", "findings": "Constats Robocop",
            "severity": "Sévérité", "rule_id": "ID de règle", "rule_name": "Nom de la règle", "location": "Emplacement", "finding": "Constat",
            "search": "Filtrer par règle, fichier ou constat...", "all": "Toutes les sévérités", "errors": "Erreurs", "warnings": "Avertissements", "info": "Informations",
            "source": "Source", "evidence": "Éléments observés", "action": "Action recommandée", "phase": "Phase", "priority": "Priorité",
            "open": "Ouvrir dans le dépôt", "show_details": "Fichiers",
            "filter_rule": "Filtrer sur cette règle",
            "robocop_ok": "Analyse Robocop terminée", "robocop_disabled": "Analyse Robocop désactivée", "robocop_unavailable": "Robocop indisponible", "robocop_error": "Analyse Robocop incomplète",
            "install": "Activer avec : pip install lib-explorer[analysis]", "no_findings": "Aucun constat Robocop pour ces filtres.", "manual_note": "Les constats sont automatisés ; les recommandations indiquées « à valider » nécessitent une revue de l’équipe.",
        }
    return {
        "tab": "Analysis", "title": "Analysis and improvement plan", "subtitle": "Automated findings, remediation priorities, and actions to validate with the team.",
        "overview": "Overview", "recommendations": "Improvement plan", "findings": "Robocop findings",
        "severity": "Severity", "rule_id": "Rule ID", "rule_name": "Rule name", "location": "Location", "finding": "Finding",
        "search": "Filter by rule, file, or finding...", "all": "All severities", "errors": "Errors", "warnings": "Warnings", "info": "Info",
        "source": "Source", "evidence": "Evidence", "action": "Recommended action", "phase": "Phase", "priority": "Priority",
        "open": "Open in repository", "show_details": "Files",
        "filter_rule": "Filter by this rule",
        "robocop_ok": "Robocop analysis complete", "robocop_disabled": "Robocop analysis disabled", "robocop_unavailable": "Robocop unavailable", "robocop_error": "Robocop analysis incomplete",
        "install": "Enable with: pip install lib-explorer[analysis]", "no_findings": "No Robocop findings match these filters.", "manual_note": "Findings are automated; recommendations marked for review require team validation.",
    }


def _keyword_key(name):
    short_name = str(name or "").rsplit(".", 1)[-1]
    return "".join(short_name.split()).replace("_", "").casefold()


def _setting_usage_key(name, kind):
    raw = str(name or "").strip()
    if kind == "resources" or raw.casefold().endswith(".py"):
        raw = raw.replace("${/}", "/").replace("\\", "/")
        raw = os.path.basename(raw)
    return raw.casefold()


def _setting_usage_badge(name, kind, settings_usage, translations):
    usage = settings_usage.get(kind, {}).get(_setting_usage_key(name, kind), {})
    count = usage.get("count", 0)
    files_label = ", ".join(sorted(usage.get("files", set()))) or "-"
    title = (
        translations["setting_usage_tooltip"]
        .replace("{count}", str(count))
        .replace("{files}", files_label)
    )
    return (
        f"<span class='usage-count setting-usage-count' title='{escape(title, quote=True)}' "
        f"aria-label='{escape(title, quote=True)}' role='note' tabindex='0' "
        f"data-i18n-usage-count='setting_usage_tooltip' data-usage-count='{count}' "
        f"data-usage-files='{escape(files_label, quote=True)}'>{count}x</span>"
    )


def _test_usage_key(file_path, test_name):
    return os.path.normcase(os.path.abspath(str(file_path or ""))), _keyword_key(test_name)


def _file_basename(file_path):
    normalized = str(file_path or "").replace("\\", "/")
    return os.path.basename(normalized) if normalized else ""


def _keyword_usage_data(result):
    counts = {}
    calls = {}
    calls_by_definition = {}
    test_calls = {}
    usage_files = {}
    definition_files = {}
    for item in result.files:
        if item.get("type") != "keywords":
            continue
        file_name = _file_basename(item.get("file") or item.get("library"))
        if not file_name:
            continue
        for name in item.get("values", []):
            definition_files.setdefault(_keyword_key(name), set()).add(file_name)
    project_keywords = {
        _keyword_key(name)
        for item in result.files
        if item.get("type") == "keywords" and item.get("keyword_type") == "user"
        for name in item.get("values", [])
    }
    technical_keywords = {
        _keyword_key(name)
        for item in result.files
        if item.get("type") == "keywords" and item.get("keyword_type") == "technical"
        for name in item.get("values", [])
    }
    for item in result.files:
        if item.get("type") != "keyword_usage" or not item.get("name"):
            continue
        name = str(item["name"])
        key = _keyword_key(name)
        if item.get("resolved_type") == "user" or key in project_keywords:
            call_kind = "user"
        elif key in technical_keywords or not getattr(result, "technical_scanned", False):
            call_kind = "technical"
        else:
            call_kind = "unresolved"
        counts[key] = counts.get(key, 0) + 1
        file_name = _file_basename(item.get("file"))
        if file_name:
            usage_files.setdefault(key, set()).add(file_name)
        parent = item.get("user_keyword")
        if parent:
            parent_key = _keyword_key(parent)
            child_key = _keyword_key(name)
            child = calls_by_definition.setdefault((parent_key, item.get("file")), {}).setdefault(
                child_key, {"name": name, "count": 0, "kind": call_kind}
            )
            child["count"] += 1
        elif item.get("test"):
            test_key = _test_usage_key(item.get("file"), item["test"])
            child = test_calls.setdefault(test_key, {}).setdefault(
                key, {"name": name, "count": 0, "kind": call_kind}
            )
            child["count"] += 1
    # Per-definition calls are kept so same-named keywords in other files are not mixed in.
    for (parent_key, file_path), children in calls_by_definition.items():
        calls[(parent_key, file_path)] = children
        merged = calls.setdefault(parent_key, {})
        for child_key, child in children.items():
            existing = merged.get(child_key)
            if existing is None:
                merged[child_key] = dict(child)
            else:
                existing["count"] = max(existing["count"], child["count"])
    return counts, calls, test_calls, usage_files, definition_files


def _render_call_items(call_items, translations, source=None):
    children = call_items.values() if isinstance(call_items, dict) else call_items
    rendered = []
    for child in children:
        repeat_count = f" ({child['count']})" if child["count"] > 1 else ""
        goto = _goto_button(translations, keyword=child["name"], source=source) if child["kind"] == "user" else ""
        rendered.append(
            f"<span class='keyword-child call-{child['kind']}'>"
            f"{escape(child['name'])}{repeat_count}{goto}</span>"
        )
    child_html = "".join(rendered)
    return child_html or f"<div class='empty'><span data-i18n='no_called_keywords'>{escape(translations['no_called_keywords'])}</span></div>"


def _keyword_pin_button(translations):
    pin_label = escape(translations["pin_keyword"], quote=True)
    return (
        f"<button class='keyword-pin' type='button' onclick='toggleKeywordPin(event, this)' aria-label='{pin_label}' title='{pin_label}' "
        f"data-i18n-title='pin_keyword' data-i18n-aria-label='pin_keyword' data-icon-pin='{escape(_PIN_ICON, quote=True)}' "
        f"data-icon-unpin='{escape(_UNPIN_ICON, quote=True)}'>{_UNPIN_ICON}</button>"
    )


def _test_call_popup(test_name, file_path, test_calls, translations, repo_path=None):
    calls = test_calls.get(_test_usage_key(file_path, test_name), {})
    goto = _goto_button(translations, path=repo_path, name=test_name) if repo_path else ""
    return (
        f"<details class='keyword-detail test-call-detail'><summary class='file-pill test-pill'>{escape(str(test_name))}</summary>"
        f"<div class='keyword-callout'><div class='keyword-callout-header'><strong><span data-i18n='keyword_calls'>{escape(translations['keyword_calls'])}</span></strong>"
        f"<span class='callout-actions'>{goto}{_keyword_pin_button(translations)}</span></div>"
        f"<div class='test-call-list'>{_render_call_items(calls, translations, repo_path)}</div></div></details>"
    )


def _suite_metadata(suite, translations, project_root):
    suite_types = suite.get("suite_types") or [suite.get("suite_type", "generic")]
    labels = {"bdd": "suite_bdd_gherkin", "ddt": "suite_ddt", "generic": "suite_generic"}
    html = "".join(
        f"<span class='suite-type' data-i18n='{labels[suite_type]}'>"
        f"{escape(translations[labels[suite_type]])}</span>"
        for suite_type in suite_types
        if suite_type in labels
    )
    if "ddt" not in suite_types or not suite.get("data_driver_file"):
        return html

    data_file = str(suite["data_driver_file"])
    data_rows = suite.get("data_driver_rows")
    if data_rows is None or not suite.get("data_driver_file_found"):
        missing_text = translations["ddt_excel_missing"].replace("{file}", data_file)
        return html + (
            f"<span class='suite-ddt-result missing' data-i18n-format='ddt_excel_missing' "
            f"data-file='{escape(data_file, quote=True)}'>{escape(missing_text)}</span>"
        )

    data_path = suite.get("data_driver_path")
    relative_data_path = _relative_path(str(Path(data_path).resolve()), project_root) if data_path else None
    if relative_data_path and not relative_data_path.startswith("../") and not os.path.isabs(relative_data_path):
        filename = (
            f"<button type='button' class='goto-code suite-ddt-filename' "
            f"data-goto-path='{escape(relative_data_path, quote=True)}' "
            f"title='{escape(translations['open_in_repo'], quote=True)}' "
            f"aria-label='{escape(translations['open_in_repo'], quote=True)}' "
            f"data-i18n-title='open_in_repo' data-i18n-aria-label='open_in_repo'>{escape(data_file)}</button>"
        )
    else:
        filename = f"<span class='suite-ddt-filename'>{escape(data_file)}</span>"
    return html + (
        f"<span class='suite-ddt-result'>{filename}</span>"
    )

def _tag_test_popup(tag, count, tagged_tests, test_calls, translations):
    tests = "".join(
        f"<span class='file-pill test-pill'>{escape(str(entry.get('test', '')))}</span>"
        for entry in tagged_tests
    )
    content = tests or f"<div class='empty'><span data-i18n='no_suites'>{escape(translations['no_suites'])}</span></div>"
    return (
        f"<details class='keyword-detail test-call-detail'><summary class='file-pill tag'>{escape(str(tag))} ({count})</summary>"
        f"<div class='keyword-callout'><div class='keyword-callout-header'><strong>{_t('tests')}</strong>{_keyword_pin_button(translations)}</div>"
        f"<div class='tag-test-list'>{content}</div></div></details>"
    )


def _keyword_pill(name, style, counts, calls, usage_files, definition_files, translations, current_file=None, project_root=None):
    key = _keyword_key(name)
    relative_file = _relative_path(current_file, project_root) if current_file and project_root else None
    collision_html = ""
    if style == "keyword-pill":
        others = sorted(definition_files.get(key, set()) - {_file_basename(current_file)})
        if others:
            files_text = ", ".join(f"'{other}'" for other in others)
            message = translations["keyword_collision"].replace("{files}", files_text)
            collision_html = (
                f"<div class='keyword-collision' data-i18n-format='keyword_collision' "
                f"data-files='{escape(files_text, quote=True)}'>{escape(message)}</div>"
            )
    count = counts.get(key, 0)
    usage_tooltip_key = "keyword_unused_tooltip" if count == 0 else "keyword_usage_tooltip"
    file_names = definition_files.get(key, set()) if count == 0 else usage_files.get(key, set())
    files_label = ", ".join(sorted(file_names)) or "-" if count else ""
    usage_tooltip = (
        translations[usage_tooltip_key]
        .replace("{count}", str(count))
        .replace("{files}", files_label)
    )
    unused_class = " unused-count" if count == 0 else ""
    own_calls = calls.get((key, current_file)) if current_file else None
    child_html = _render_call_items(own_calls if own_calls is not None else calls.get(key, {}), translations, relative_file)
    if style == "keyword-pill":
        goto = _goto_button(translations, path=relative_file, name=name) if relative_file else _goto_button(translations, keyword=name)
    else:
        goto = ""
    return (
        f"<details class='keyword-detail'><summary class='file-pill {style}'>"
        f"{escape(str(name))}<span class='usage-count{unused_class}' title='{escape(usage_tooltip, quote=True)}' "
        f"aria-label='{escape(usage_tooltip, quote=True)}' role='note' tabindex='0' "
        f"data-i18n-usage-count='{usage_tooltip_key}' data-usage-count='{count}' data-usage-files='{escape(files_label, quote=True)}'>{count}x</span></summary>"
        f"<div class='keyword-callout'><div class='keyword-callout-header'><strong><span data-i18n='keyword_calls'>{escape(translations['keyword_calls'])}</span></strong>"
        f"<span class='callout-actions'>{goto}{_keyword_pin_button(translations)}</span></div>"
        f"{collision_html}{child_html}</div></details>"
    )


_REPO_SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".idea"}
_REPO_BINARY_EXTENSIONS = {
    ".xlsx", ".xlsm", ".xls", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".zip", ".gz", ".7z", ".exe", ".dll", ".pyc", ".whl",
}
_REPO_OFFICE_EXTENSIONS = {".docx", ".pptx"}
_REPO_OFFICE_LIMIT = 5_000_000
_REPO_OFFICE_UNPACKED_LIMIT = 20_000_000
_REPO_MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".ico": "image/x-icon", ".pdf": "application/pdf",
}
_REPO_EXCEL_EXTENSIONS = {".xlsx", ".xlsm"}
_REPO_MEDIA_LIMIT = 5_000_000
_SHEET_MAX_ROWS = 1000
_SHEET_MAX_COLUMNS = 60
_ROBOT_CELL_SEPARATOR = re.compile(r"\s{2,}|\t")
_REPO_FILE_LIMIT = 400_000
_REPO_TOTAL_LIMIT = 20_000_000
_EMBED_ARTIFACT_NAMES = {"log.html", "report.html"}
_EMBED_ARTIFACT_LIMIT = 10_000_000
_EMBED_ARTIFACTS_TOTAL = 30_000_000
_REPO_MAX_FILES = 3000
_GRAPH_MAX_NODES = 150
_GRAPH_MAX_DEPTH = 5


def _normalized_path(file_path):
    return os.path.normcase(os.path.abspath(str(file_path or "")))


def _relative_path(target, base):
    try:
        relative = os.path.relpath(os.path.abspath(str(target)), base)
    except ValueError:
        return str(target)
    return relative.replace(os.sep, "/")


def _embedded_artifacts(artifacts):
    embedded = {}
    total = 0
    for artifact in artifacts:
        artifact_path = str(artifact.get("path", ""))
        name = os.path.basename(artifact_path).lower()
        key = _normalized_path(artifact_path)
        if name not in _EMBED_ARTIFACT_NAMES or key in embedded:
            continue
        try:
            size = os.path.getsize(artifact_path)
            if size > _EMBED_ARTIFACT_LIMIT or total + size > _EMBED_ARTIFACTS_TOTAL:
                continue
            with open(artifact_path, encoding="utf-8", errors="replace") as handle:
                content = handle.read()
        except OSError:
            continue
        total += size
        embedded[key] = {
            "id": f"a{len(embedded)}", "name": name, "source": artifact_path,
            "dir": _normalized_path(os.path.dirname(artifact_path)), "content": content,
        }
    return embedded


_ARTIFACT_SCRIPT = r"""
    <style>
    .artifact-viewer { position:fixed; inset:0; z-index:10000; display:flex; flex-direction:column; background:white; }
    .artifact-viewer[hidden] { display:none; }
    .artifact-bar { display:flex; align-items:center; gap:8px; padding:8px 14px; border-bottom:1px solid #e5e7eb; background:#f8fafc; font-family:Segoe UI, Arial, sans-serif; }
    .artifact-bar .artifact-title { margin-right:auto; color:#374151; font-weight:700; font-size:14px; }
    .artifact-bar button { padding:6px 14px; border:1px solid #dbe2ea; border-radius:8px; background:white; color:#374151; font-weight:700; cursor:pointer; }
    .artifact-bar button.active { border-color:#93c5fd; background:#dbeafe; color:#1d4ed8; }
    .artifact-bar button[hidden] { display:none; }
    .artifact-viewer iframe { flex:1; width:100%; border:0; }
    </style>
    <script>
    (() => {
        const artifacts = JSON.parse(document.getElementById("artifact-data").textContent);
        const sibling = (id, name) => Object.keys(artifacts).find(key => artifacts[key].dir === artifacts[id].dir && artifacts[key].name === name);
        // Robot report and log locate each other through window.settings logURL / reportURL.
        const withSetting = (html, key, url) => html.replace(new RegExp(`"${key}":"[^"]*"`), `"${key}":${JSON.stringify(url)}`);
        const bridge = hash => `<script>(() => {
            if(${JSON.stringify(hash)} && !location.hash) location.hash = ${JSON.stringify(hash)};
            document.addEventListener("click", event => {
                const link = event.target.closest && event.target.closest("a[href]");
                const match = link && link.getAttribute("href").match(/^rf-artifact:(log|report)(#.*)?$/);
                if(!match) return;
                event.preventDefault();
                parent.postMessage({rfArtifact: match[1], hash: match[2] || ""}, "*");
            }, true);
        })();<\/script>`;

        const viewer = document.createElement("div");
        viewer.className = "artifact-viewer";
        viewer.hidden = true;
        viewer.innerHTML = `<div class="artifact-bar"><span class="artifact-title"></span>`
            + `<button type="button" data-kind="report">Report</button><button type="button" data-kind="log">Log</button>`
            + `<button type="button" data-kind="close" aria-label="Close" title="Esc">\u2715</button></div>`
            + `<iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads"></iframe>`;
        document.body.appendChild(viewer);
        const frame = viewer.querySelector("iframe");
        let current = null;

        function openArtifact(id, hash){
            const item = artifacts[id];
            const log = sibling(id, "log.html");
            const report = sibling(id, "report.html");
            let html = withSetting(item.content, "logURL", log ? "rf-artifact:log" : "");
            html = withSetting(html, "reportURL", report ? "rf-artifact:report" : "");
            html = /<head[^>]*>/i.test(html) ? html.replace(/<head[^>]*>/i, head => head + bridge(hash)) : bridge(hash) + html;
            current = id;
            viewer.querySelector(".artifact-title").textContent = item.path;
            for(const button of viewer.querySelectorAll("[data-kind=report], [data-kind=log]")){
                const target = button.dataset.kind === "log" ? log : report;
                button.hidden = !target;
                button.classList.toggle("active", target === id);
            }
            frame.srcdoc = html;
            viewer.hidden = false;
            document.body.style.overflow = "hidden";
        }

        function closeArtifact(){
            viewer.hidden = true;
            frame.srcdoc = "";
            document.body.style.overflow = "";
        }

        viewer.querySelector(".artifact-bar").addEventListener("click", event => {
            const kind = event.target.closest("button")?.dataset.kind;
            if(kind === "close") closeArtifact();
            else if(kind && current) openArtifact(sibling(current, `${kind}.html`), "");
        });
        window.addEventListener("message", event => {
            if(event.source !== frame.contentWindow || !event.data || !event.data.rfArtifact) return;
            const target = sibling(current, `${event.data.rfArtifact}.html`);
            if(target) openArtifact(target, event.data.hash);
        });
        document.addEventListener("keydown", event => {
            if(event.key === "Escape" && !viewer.hidden) closeArtifact();
        });
        document.addEventListener("click", event => {
            const link = event.target.closest("a[data-artifact]");
            if(!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
            event.preventDefault();
            openArtifact(link.dataset.artifact, "");
        });
    })();
    </script>
"""


def _read_repo_text(file_path):
    with open(file_path, "rb") as handle:
        data = handle.read(_REPO_FILE_LIMIT + 1)
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8-sig", errors="replace")


def _read_office_text(file_path, extension):
    with zipfile.ZipFile(file_path) as archive:
        members = archive.infolist()
        if len(members) > 2000 or sum(member.file_size for member in members) > _REPO_OFFICE_UNPACKED_LIMIT:
            return None
    if extension == ".docx":
        if _load_docx is None:
            return None
        document = _load_docx(file_path)
        blocks = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
        for table in document.tables:
            blocks.extend("\t".join(cell.text for cell in row.cells) for row in table.rows)
        return "\n".join(blocks)
    if _load_pptx is None:
        return None
    presentation = _load_pptx(file_path)
    slides = []
    for index, slide in enumerate(presentation.slides, 1):
        lines = [f"Slide {index}"]
        lines.extend(shape.text for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip())
        slides.append("\n".join(lines))
    return "\n\n".join(slides)


# Default Office theme, in the index order used by Excel style colors.
_EXCEL_THEME_COLORS = ["FFFFFF", "000000", "E7E6E6", "44546A", "4472C4", "ED7D31", "A5A5A5", "FFC000", "5B9BD5", "70AD47", "0563C1", "954F72"]
_EXCEL_HORIZONTAL = {"left": "left", "center": "center", "centerContinuous": "center", "distributed": "center", "right": "right", "justify": "justify", "fill": "left"}
_EXCEL_VERTICAL = {"top": "top", "center": "middle", "distributed": "middle", "justify": "middle"}


def _excel_color(color):
    if color is None:
        return None
    try:
        if color.type == "rgb" and isinstance(color.rgb, str):
            value = color.rgb[-6:]
        elif color.type == "theme":
            value = _EXCEL_THEME_COLORS[color.theme] if color.theme < len(_EXCEL_THEME_COLORS) else None
        elif color.type == "indexed":
            from openpyxl.styles.colors import COLOR_INDEX

            value = COLOR_INDEX[color.indexed][-6:] if color.indexed < 64 else None
        else:
            value = None
        tint = float(color.tint or 0)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None
    if not value:
        return None
    channels = [int(value[index:index + 2], 16) for index in (0, 2, 4)]
    if tint:
        channels = [round(c * (1 + tint)) if tint < 0 else round(c + (255 - c) * tint) for c in channels]
    return "#" + "".join(f"{max(0, min(255, c)):02x}" for c in channels)


def _excel_display(cell):
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime.datetime):
        return value.strftime("%d/%m/%Y %H:%M" if value.time() != datetime.time() else "%d/%m/%Y")
    if isinstance(value, datetime.date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, datetime.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, (int, float)):
        number_format = str(cell.number_format or "General")
        decimals = re.search(r"0\.(0+)", number_format)
        digits = len(decimals.group(1)) if decimals else 0
        if "%" in number_format:
            return f"{value * 100:.{digits}f}%"
        if decimals:
            return f"{value:.{digits}f}"
        return str(int(value)) if float(value).is_integer() else f"{value:.10g}"
    return str(value)


def _excel_cell_style(cell):
    parts = []
    font = cell.font
    if font is not None:
        if font.b:
            parts.append("font-weight:700")
        if font.i:
            parts.append("font-style:italic")
        decorations = [name for name, enabled in (("underline", font.u), ("line-through", font.strike)) if enabled]
        if decorations:
            parts.append(f"text-decoration:{' '.join(decorations)}")
        if font.sz and float(font.sz) != 11:
            parts.append(f"font-size:{float(font.sz) * 4 / 3:.1f}px")
        color = _excel_color(font.color)
        if color and color != "#000000":
            parts.append(f"color:{color}")
    if cell.fill is not None and cell.fill.fill_type == "solid":
        background = _excel_color(cell.fill.fgColor)
        if background:
            parts.append(f"background:{background}")
    alignment = cell.alignment
    numeric = isinstance(cell.value, (int, float, datetime.date, datetime.time)) and not isinstance(cell.value, bool)
    horizontal = _EXCEL_HORIZONTAL.get(alignment.horizontal) if alignment is not None else None
    if horizontal or numeric:
        parts.append(f"text-align:{horizontal or 'right'}")
    if alignment is not None:
        if alignment.vertical in _EXCEL_VERTICAL:
            parts.append(f"vertical-align:{_EXCEL_VERTICAL[alignment.vertical]}")
        if alignment.wrap_text:
            parts.append("white-space:pre-wrap;word-break:break-word")
        if alignment.indent:
            parts.append(f"padding-left:{3 + int(alignment.indent) * 9}px")
    if cell.border is not None:
        for side in ("left", "right", "top", "bottom"):
            border = getattr(cell.border, side)
            style = getattr(border, "style", None)
            if not style:
                continue
            width = 3 if style in ("thick", "double") else 2 if style.startswith("medium") else 1
            line = "double" if style == "double" else "dotted" if style in ("dotted", "hair") else "dashed" if "ash" in style else "solid"
            parts.append(f"border-{side}:{width}px {line} {_excel_color(border.color) or '#000000'}")
    return ";".join(parts)


def _read_excel_sheets(file_path):
    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell

    workbook = load_workbook(file_path, data_only=True)
    sheets = []
    try:
        for sheet in workbook.worksheets:
            max_row = min(sheet.max_row, _SHEET_MAX_ROWS)
            max_col = min(sheet.max_column, _SHEET_MAX_COLUMNS)
            styles = []
            style_index = {}
            rows = []
            for row in sheet.iter_rows(min_row=1, max_row=max_row, max_col=max_col):
                cells = []
                for cell in row:
                    if isinstance(cell, MergedCell):
                        cells.append("")
                        continue
                    text = _excel_display(cell)
                    css = _excel_cell_style(cell)
                    if not css:
                        cells.append(text)
                        continue
                    if css not in style_index:
                        style_index[css] = len(styles)
                        styles.append(css)
                    cells.append([text, style_index[css]])
                while cells and cells[-1] == "":
                    cells.pop()
                rows.append(cells)
            while rows and not rows[-1]:
                rows.pop()
            default_width = sheet.sheet_format.defaultColWidth or 8.43
            widths = [round(default_width * 7 + 5)] * max_col
            for dimension in sheet.column_dimensions.values():
                if not dimension.min:
                    continue
                for column in range(dimension.min, min(dimension.max or dimension.min, max_col) + 1):
                    widths[column - 1] = 0 if dimension.hidden else round((dimension.width or default_width) * 7 + 5)
            heights = {
                index - 1: round(dimension.ht * 4 / 3)
                for index, dimension in sheet.row_dimensions.items()
                if index <= max_row and dimension.ht
            }
            merges = [
                [merged.min_row - 1, merged.min_col - 1, min(merged.max_row, max_row) - 1, min(merged.max_col, max_col) - 1]
                for merged in sheet.merged_cells.ranges
                if merged.min_row <= max_row and merged.min_col <= max_col
            ]
            sheets.append({
                "name": sheet.title,
                "rows": rows,
                "styles": styles,
                "widths": widths,
                "heights": heights,
                "merges": merges,
                "grid": sheet.sheet_view.showGridLines is not False,
                "truncated": sheet.max_row > _SHEET_MAX_ROWS or sheet.max_column > _SHEET_MAX_COLUMNS,
            })
    finally:
        workbook.close()
    return sheets


def _csv_sheet(content, name, extension):
    try:
        dialect = csv.Sniffer().sniff(content[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if extension == ".tsv" else csv.excel
    rows = []
    truncated = False
    for row in csv.reader(io.StringIO(content), dialect):
        if len(rows) >= _SHEET_MAX_ROWS:
            truncated = True
            break
        truncated = truncated or len(row) > _SHEET_MAX_COLUMNS
        rows.append([[value, 0] if re.fullmatch(r"-?\d+(?:[.,]\d+)?", value.strip()) else value for value in row[:_SHEET_MAX_COLUMNS]])
    while rows and not any(rows[-1]):
        rows.pop()
    widths = []
    for row in rows:
        for column, value in enumerate(row):
            text = value[0] if isinstance(value, list) else value
            width = min(max(64, len(text) * 7 + 12), 320)
            if column < len(widths):
                widths[column] = max(widths[column], width)
            else:
                widths.append(width)
    return {
        "name": os.path.splitext(name)[0], "rows": rows, "styles": ["text-align:right"], "widths": widths,
        "heights": {}, "merges": [], "grid": True, "truncated": truncated,
    }


def _repo_import_path(value, base_dir, root):
    target = value.replace("${/}", "/").replace("${CURDIR}", base_dir)
    if "${" in target:
        return None
    for base in (base_dir, root):
        candidate = os.path.normpath(os.path.join(base, target))
        if os.path.isfile(candidate):
            try:
                relative = os.path.relpath(candidate, root)
            except ValueError:
                return None
            return None if relative.startswith("..") else relative.replace(os.sep, "/")
    return None


def _installed_resource(value):
    """(distribution name, file) of a Resource import such as ``Package/Keywords.resource`` shipped by an installed package."""
    parts = [part for part in str(value or "").replace("\\", "/").split("/") if part and part != "."]
    if len(parts) < 2 or "${" in str(value):
        return None
    # In a delegated run only the target environment's packages count, as RobotCode sees them.
    from rf_explorer import scanner
    if scanner.MODULE_PATHS is None:
        try:
            distribution = importlib.metadata.distribution(parts[0])
        except importlib.metadata.PackageNotFoundError:
            return None
    else:
        distribution = next(iter(importlib.metadata.distributions(name=parts[0], path=scanner.MODULE_PATHS)), None)
        if distribution is None:
            return None
    wanted = [part.casefold() for part in parts[1:]]
    for packaged_file in distribution.files or ():
        file_parts = [part.casefold() for part in str(packaged_file).replace("\\", "/").split("/")]
        if len(file_parts) >= len(wanted) and file_parts[-len(wanted):] == wanted:
            located = Path(distribution.locate_file(packaged_file))
            if located.is_file():
                return distribution.metadata.get("Name", parts[0]), str(located)
    return None


def _installed_resource_distribution(value):
    found = _installed_resource(value)
    return found[0] if found else None


def _robot_dependencies(content, file_path, root):
    imports = []
    variables = []
    section = ""
    base_dir = os.path.dirname(file_path)
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("*"):
            section = stripped.strip("* ").casefold()
            continue
        if not stripped or stripped.startswith("#") or line[0].isspace():
            continue
        cells = [cell for cell in _ROBOT_CELL_SEPARATOR.split(stripped) if cell]
        if section.startswith("setting") and len(cells) > 1 and cells[0].casefold() in ("resource", "library", "variables"):
            kind = cells[0].casefold()
            path = _repo_import_path(cells[1], base_dir, root)
            if kind == "resource" and path is None and _installed_resource_distribution(cells[1]):
                kind = "library"
            imports.append({"kind": kind, "name": cells[1], "path": path})
        elif section.startswith("variable") and cells[0][:2] in ("${", "@{", "&{", "%{"):
            variables.append(cells[0].rstrip("= "))
    return imports, variables


def _file_graph(file_path, tests, defined, keyword_calls, test_calls, template=None, user_keys=frozenset(), dependencies=None):
    defined_keys = {_keyword_key(name) for name in defined}
    template_key = _keyword_key(template) if template else None
    nodes = {}
    edges = {}
    queue = []
    truncated = False

    def add_node(node_id, label, kind, level, key):
        nonlocal truncated
        if node_id in nodes:
            return True
        if len(nodes) >= _GRAPH_MAX_NODES:
            truncated = True
            return False
        nodes[node_id] = {
            "id": node_id, "label": label, "kind": kind, "level": level,
            "defined": kind == "test" or key in defined_keys,
        }
        if kind == "user" and key not in defined_keys and isinstance(user_keys, dict) and key in user_keys:
            nodes[node_id]["path"], nodes[node_id]["reveal"] = user_keys[key]
        queue.append((node_id, key, kind, level))
        return True

    def expand(start):
        nonlocal truncated
        index = start
        while index < len(queue):
            node_id, key, kind, level = queue[index]
            index += 1
            if kind == "test":
                children = test_calls.get(_test_usage_key(file_path, key), {})
                if template_key and template_key not in children:
                    template_kind = "user" if template_key in user_keys or template_key in defined_keys else "unresolved"
                    children = {template_key: {"name": template, "count": 1, "kind": template_kind}, **children}
            elif kind == "user":
                children = keyword_calls.get(key, {})
            else:
                continue
            if children and level >= _GRAPH_MAX_DEPTH:
                truncated = True
                continue
            for child_key, child in children.items():
                child_id = f"k:{child_key}"
                if add_node(child_id, child["name"], child["kind"], level + 1, child_key):
                    edge = edges.setdefault((node_id, child_id), {"from": node_id, "to": child_id, "count": 0})
                    edge["count"] += child["count"]
        return index

    for test in tests:
        add_node(f"t:{test}", test, "test", 0, test)
    if not tests:
        for name in defined:
            add_node(f"k:{_keyword_key(name)}", name, "user", 0, _keyword_key(name))
    processed = expand(0)
    # Suite keywords that no test reaches still belong to the file's graph.
    for name in defined:
        add_node(f"k:{_keyword_key(name)}", name, "user", 1, _keyword_key(name))
    expand(processed)
    if not nodes and dependencies:
        imports, variables = dependencies
        add_node("f:", os.path.basename(file_path), "file", 0, None)
        children = [(f"i:{item['kind']}:{item['name']}", item["name"], item["kind"], item["path"]) for item in imports]
        children += [(f"v:{name}", name, "variable", None) for name in variables]
        for node_id, label, kind, target in children:
            short_label = label.replace("${/}", "/").replace("\\", "/").rsplit("/", 1)[-1] if kind != "variable" else label
            if not add_node(node_id, short_label, kind, 1, None):
                continue
            nodes[node_id]["defined"] = kind == "variable"
            if short_label != label:
                nodes[node_id]["title"] = label
            if target:
                nodes[node_id]["path"] = target
            edges[("f:", node_id)] = {"from": "f:", "to": node_id, "count": 1}
    return {"nodes": list(nodes.values()), "edges": list(edges.values()), "truncated": truncated}


def _strongly_connected(graph):
    index = {}
    low = {}
    stack = []
    on_stack = set()
    components = []

    def visit(node):
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for target in graph.get(node, ()):
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in on_stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            component = set()
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.add(member)
                if member == node:
                    break
            components.append(component)

    for node in graph:
        if node not in index:
            visit(node)
    return components


def _reachable(start, graph):
    seen = {start}
    pending = [start]
    while pending:
        for target in graph.get(pending.pop(), ()):
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


def _architecture(root, dependencies, result):
    tests_by_file = {}
    keywords_by_file = {}
    calls_by_file = {}
    for item in result.files:
        if not item.get("file"):
            continue
        rel = _relative_path(item["file"], root)
        if item.get("type") == "suite":
            tests_by_file[rel] = tests_by_file.get(rel, 0) + int(item.get("test_count") or len(item.get("tests", [])))
        elif item.get("type") == "keywords" and item.get("keyword_type") == "user":
            keywords_by_file.setdefault(rel, set()).update(_keyword_key(name) for name in item.get("values", []))
        elif item.get("type") == "keyword_usage" and item.get("name"):
            calls_by_file.setdefault(rel, set()).add(_keyword_key(item["name"]))

    nodes = {}
    for rel in dependencies:
        kind = "suite" if rel in tests_by_file or rel.casefold().endswith(".robot") else "resource"
        nodes[f"f:{rel}"] = {"id": f"f:{rel}", "label": os.path.basename(rel), "kind": kind, "path": rel, "title": rel}
    file_graph = {rel: set() for rel in dependencies}
    edges = {}
    for rel, (imports, _variables) in dependencies.items():
        for item in imports:
            target = item["path"]
            if target:
                node_id = f"f:{target}"
                kind = "library" if item["kind"] == "library" else "variables" if item["kind"] == "variables" else "resource"
                nodes.setdefault(node_id, {"id": node_id, "label": os.path.basename(target), "kind": kind, "path": target, "title": target})
                file_graph[rel].add(target)
            elif item["kind"] == "library":
                node_id = f"l:{item['name'].casefold()}"
                nodes.setdefault(node_id, {"id": node_id, "label": item["name"], "kind": "library", "title": item["name"]})
            else:
                node_id = f"u:{item['name']}"
                label = item["name"].replace("${/}", "/").replace("\\", "/").rsplit("/", 1)[-1]
                nodes.setdefault(node_id, {"id": node_id, "label": label, "kind": "unresolved", "title": item["name"]})
            edges[(f"f:{rel}", node_id)] = {"from": f"f:{rel}", "to": node_id, "count": 1}

    reverse = {}
    for source, targets in file_graph.items():
        for target in targets:
            reverse.setdefault(target, set()).add(source)

    cycles = [component for component in _strongly_connected(file_graph)
              if len(component) > 1 or any(member in file_graph.get(member, ()) for member in component)]
    cycle_of = {member: index for index, component in enumerate(cycles) for member in component}
    unused = 0
    for (source_id, target_id), edge in edges.items():
        source, target = source_id[2:], target_id[2:]
        if not target_id.startswith("f:") or target not in dependencies:
            continue
        if source in cycle_of and cycle_of.get(target) == cycle_of[source]:
            edge["flag"] = "cycle"
            continue
        provided = _reachable(target, file_graph)
        keywords = set().union(*(keywords_by_file.get(member, set()) for member in provided))
        provides_variables = any(dependencies.get(member, ((), ()))[1] or member not in dependencies for member in provided)
        consumers = _reachable(source, reverse)
        if keywords and not provides_variables and not any(calls_by_file.get(member, set()) & keywords for member in consumers):
            edge["flag"] = "unused"
            unused += 1

    orphans = 0
    for node in nodes.values():
        rel = node.get("path")
        if not rel or not node["id"].startswith("f:"):
            continue
        importers = sorted(reverse.get(rel, ()))
        node["importers"] = importers
        if node["kind"] == "suite":
            node["tests"] = tests_by_file.get(rel, 0)
        elif rel in keywords_by_file:
            node["keywords"] = len(keywords_by_file[rel])
        flags = []
        if node["kind"] == "resource" and rel in dependencies and not importers:
            flags.append("orphan")
            orphans += 1
        if rel in cycle_of:
            flags.append("cycle")
        if flags:
            node["flags"] = flags

    levels = {}
    for starts, base in (([rel for rel in dependencies if rel in tests_by_file], 0), (list(dependencies), 1)):
        pending = [(rel, base) for rel in starts if rel not in levels]
        for rel, level in pending:
            levels.setdefault(rel, level)
        while pending:
            rel, level = pending.pop(0)
            for target in sorted(file_graph.get(rel, ())):
                if target not in levels:
                    levels[target] = level + 1
                    pending.append((target, level + 1))
    file_depth = max(levels.values(), default=0)
    for node in nodes.values():
        if node["id"].startswith("f:") and node["path"] in levels and node["kind"] != "library":
            node["level"] = levels[node["path"]]
        else:
            node["level"] = file_depth + 1
    return {
        "mode": "architecture",
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "summary": {"orphan": orphans, "cycle": len(cycles), "unused": unused},
        "layout": {"nodeWidth": 240, "nodeHeight": 54, "rowGap": 16, "columnGap": 110},
    }


def _repository_data(scanned_path, output_path, result, keyword_calls, test_calls, *, graphs_only=False):
    root = os.path.abspath(scanned_path if os.path.isdir(scanned_path) else os.path.dirname(scanned_path))
    output_key = _normalized_path(output_path)
    suite_tests = {}
    suite_templates = {}
    defined_keywords = {}
    user_keys = {}
    keyword_sources = {}
    for item in result.files:
        if item.get("type") == "suite":
            suite_tests.setdefault(_normalized_path(item.get("file")), []).extend(item.get("tests", []))
            if item.get("test_template"):
                suite_templates[_normalized_path(item.get("file"))] = item["test_template"]
        elif item.get("type") == "keywords" and item.get("keyword_type") == "user":
            defined_keywords.setdefault(_normalized_path(item.get("file")), []).extend(item.get("values", []))
            for keyword in item.get("values", []):
                user_keys.setdefault(_keyword_key(keyword), (_relative_path(item.get("file"), root), keyword))
                keyword_sources.setdefault(_keyword_key(keyword), []).append([_relative_path(item.get("file"), root), keyword])

    duplicate_keywords_by_file = {}
    for sources in keyword_sources.values():
        if len(sources) < 2:
            continue
        source_files = sorted({source[0] for source in sources})
        for source_path, keyword in sources:
            other_files = sorted({os.path.basename(path) for path in source_files if path != source_path})
            if not other_files:
                other_files = [os.path.basename(source_path)]
            duplicate_keywords_by_file.setdefault(source_path, []).append({"name": keyword, "files": other_files})

    files = []
    robot_dependencies = {}
    total = 0
    truncated = False
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted((name for name in dirs if name not in _REPO_SKIP_DIRS), key=str.casefold)
        for name in sorted(names, key=str.casefold):
            if len(files) >= _REPO_MAX_FILES:
                truncated = True
                break
            full_path = os.path.join(current, name)
            file_key = _normalized_path(full_path)
            if file_key == output_key:
                continue
            extension = os.path.splitext(name)[1].lower()
            if graphs_only and extension not in (".robot", ".resource"):
                continue
            try:
                size = os.path.getsize(full_path)
            except OSError:
                continue
            entry = {"path": os.path.relpath(full_path, root).replace(os.sep, "/")}
            media_type = _REPO_MEDIA_TYPES.get(extension)
            if media_type or extension in _REPO_EXCEL_EXTENSIONS:
                if size > _REPO_MEDIA_LIMIT or total + size > _REPO_TOTAL_LIMIT:
                    entry["too_large"] = True
                elif media_type:
                    try:
                        with open(full_path, "rb") as handle:
                            entry["data"] = base64.b64encode(handle.read()).decode("ascii")
                    except OSError:
                        continue
                    entry["media"] = media_type
                    total += len(entry["data"])
                else:
                    try:
                        sheets = _read_excel_sheets(full_path)
                    except Exception:
                        entry["binary"] = True
                    else:
                        entry["sheets"] = sheets
                        total += sum(len(cell if isinstance(cell, str) else cell[0]) for sheet in sheets for row in sheet["rows"] for cell in row)
            elif extension in _REPO_OFFICE_EXTENSIONS:
                if size > _REPO_OFFICE_LIMIT or total + size > _REPO_TOTAL_LIMIT:
                    entry["too_large"] = True
                else:
                    try:
                        content = _read_office_text(full_path, extension)
                    except Exception:
                        content = None
                    if content is None:
                        entry["binary"] = True
                    elif len(content.encode("utf-8")) > _REPO_FILE_LIMIT:
                        entry["too_large"] = True
                    else:
                        entry["content"] = content
                        entry["office"] = True
                        total += size
            elif extension in _REPO_BINARY_EXTENSIONS:
                entry["binary"] = True
            elif size > _REPO_FILE_LIMIT or total + size > _REPO_TOTAL_LIMIT:
                entry["too_large"] = True
            else:
                try:
                    content = _read_repo_text(full_path)
                except OSError:
                    continue
                if content is None:
                    entry["binary"] = True
                else:
                    entry["content"] = content
                    total += len(content)
                    if extension in (".csv", ".tsv"):
                        entry["sheets"] = [_csv_sheet(content, name, extension)]
            if extension in (".robot", ".resource"):
                dependencies = _robot_dependencies(entry["content"], full_path, root) if "content" in entry else None
                if dependencies:
                    robot_dependencies[entry["path"]] = dependencies
                entry["graph"] = _file_graph(
                    full_path,
                    suite_tests.get(file_key, []),
                    defined_keywords.get(file_key, []),
                    keyword_calls,
                    test_calls,
                    suite_templates.get(file_key),
                    user_keys,
                    dependencies,
                )
            if entry["path"] in duplicate_keywords_by_file:
                entry["duplicate_keywords"] = duplicate_keywords_by_file[entry["path"]]
            files.append(entry)
        if truncated:
            break
    architecture = _architecture(root, robot_dependencies, result)
    orphan_paths = {
        node["path"] for node in architecture["nodes"]
        if "orphan" in node.get("flags", []) and node.get("path")
    }
    for item in files:
        if item["path"] in orphan_paths:
            item["orphan"] = True

    return {
        "root": os.path.basename(root) or root, "files": files, "truncated": truncated,
        "keywords": {key: list(target) for key, target in user_keys.items()},
        "keywordSources": keyword_sources,
        "architecture": architecture,
    }


_REPO_STYLE = """
    <style>
    .report-tabs { display:flex; gap:6px; margin:0 0 22px; border-bottom:1px solid #e5e7eb; }
    .report-tab { padding:10px 18px; border:none; border-bottom:3px solid transparent; background:none; color:#6b7280; font-size:15px; font-weight:700; cursor:pointer; }
    .report-tab:hover { color:#1f2937; }
    .report-tab.active { color:#1f2937; border-bottom-color:#3b82f6; }
    .analysis-panel { padding:8px 0 28px; }
    .analysis-heading { margin:0 0 18px; }
    .analysis-heading h2 { margin:0 0 5px; color:#172033; font-size:25px; }
    .analysis-heading p { color:#64748b; font-size:14px; }
    .analysis-status { display:inline-flex; align-items:center; gap:7px; margin-top:10px; padding:5px 10px; border:1px solid #dbe2ea; border-radius:999px; background:#f8fafc; color:#475569; font-size:12px; font-weight:700; }
    .analysis-status.complete { border-color:#bbf7d0; background:#f0fdf4; color:#166534; }
    .analysis-status.error, .analysis-status.unavailable { border-color:#fed7aa; background:#fff7ed; color:#9a3412; }
    .analysis-kpis { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:10px; margin:14px 0 24px; }
    @media(max-width:1100px){.analysis-kpis{grid-template-columns:repeat(4,minmax(0,1fr));}}
    @media(max-width:620px){.analysis-kpis{grid-template-columns:repeat(2,minmax(0,1fr));}}
    .analysis-kpi { display:block; width:100%; min-width:0; padding:13px 14px; border:1px solid #e2e8f0; border-top:3px solid #64748b; border-radius:8px; background:white; color:inherit; font:inherit; text-align:left; cursor:pointer; transition:transform .2s, border-color .15s, background .15s, box-shadow .2s; }
    .analysis-kpi:hover, .analysis-kpi:focus-visible { transform:translateY(-4px); border-color:#93c5fd; background:#f8fbff; box-shadow:0 10px 18px rgba(59,130,246,.16); outline:none; }
    .analysis-kpi.good { border-top-color:#16a34a; }
    .analysis-kpi.risk { border-top-color:#c2410c; }
    .analysis-kpi-label { color:#64748b; font-size:11px; font-weight:700; }
    .analysis-kpi-value { margin-top:5px; color:#172033; font-size:26px; font-weight:800; line-height:1.1; }
    .analysis-block { margin-top:22px; }
    .analysis-block h3 { margin:0 0 10px; color:#172033; font-size:17px; }
    .analysis-robo-summary { display:flex; flex-wrap:wrap; gap:8px; margin:8px 0 14px; }
    .analysis-severity, .analysis-priority, .analysis-source { display:inline-flex; align-items:center; width:max-content; padding:3px 8px; border-radius:999px; font-size:11px; font-weight:700; white-space:nowrap; }
    .analysis-severity.E { background:#fee2e2; color:#991b1b; }
    .analysis-severity.W { background:#ffedd5; color:#9a3412; }
    .analysis-severity.I { background:#e0f2fe; color:#075985; }
    .analysis-filter-chip { border:0; font:inherit; cursor:pointer; transition:transform .15s, box-shadow .15s; }
    .analysis-filter-chip:hover, .analysis-filter-chip:focus-visible { transform:translateY(-2px); box-shadow:0 3px 8px rgba(15,23,42,.16); outline:2px solid #93c5fd; outline-offset:1px; }
    .analysis-priority.high { background:#fee2e2; color:#991b1b; }
    .analysis-priority.medium { background:#ffedd5; color:#9a3412; }
    .analysis-priority.review { background:#e2e8f0; color:#334155; }
    .analysis-source { background:#e0f2fe; color:#075985; }
    .analysis-phase { margin:0 0 14px; padding:14px 16px; border:1px solid #e2e8f0; border-radius:8px; background:white; }
    .analysis-phase h4 { margin:0 0 10px; color:#334155; font-size:14px; }
    .analysis-rec { display:grid; grid-template-columns:minmax(150px, .7fr) minmax(180px, 1fr) minmax(240px, 1.5fr); gap:12px; padding:11px 0; border-top:1px solid #edf0f5; }
    .analysis-rec-title { color:#1f2937; font-size:13px; font-weight:700; }
    .analysis-rec p { margin:5px 0 0; color:#64748b; font-size:12px; line-height:1.45; }
    .analysis-rec-action { color:#334155; font-size:12px; line-height:1.5; }
    .analysis-details { margin-top:6px; color:#475569; font-size:10px; }
    .analysis-details summary { width:max-content; max-width:100%; color:#475569; cursor:pointer; }
    .analysis-detail-list { display:grid; gap:7px; margin:8px 0 0 12px; }
    .analysis-detail-group > strong { display:block; margin-bottom:3px; color:#475569; font-size:11px; }
    .analysis-detail-paths { display:grid; gap:3px; }
    .analysis-location { display:inline-flex; align-items:center; gap:4px; min-width:0; max-width:100%; padding:2px 5px; border:1px solid #dbeafe; border-radius:4px; background:#eff6ff; color:#0969da; font-family:Consolas,"Courier New",monospace; font-size:10px; text-align:left; text-decoration:none; white-space:nowrap; overflow:hidden; cursor:pointer; }
    .analysis-location span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
    .analysis-location:hover { border-color:#93c5fd; background:#dbeafe; color:#0550ae; text-decoration:underline; }
    .analysis-location svg { flex:none; width:13px; height:13px; fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
    @media(max-width:800px){.analysis-rec{grid-template-columns:1fr;gap:6px;}}
    .analysis-findings-tools { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:10px 0; }
    .analysis-findings-tools input, .analysis-findings-tools select { min-height:36px; padding:7px 10px; border:1px solid #cbd5e1; border-radius:6px; background:white; color:#334155; font:inherit; font-size:12px; }
    .analysis-findings-tools input { flex:1; min-width:210px; }
    .analysis-findings-count { color:#64748b; font-size:12px; }
    .analysis-table-wrap { max-height:560px; overflow:auto; border:1px solid #e2e8f0; border-radius:8px; background:white; }
    .analysis-table { width:100%; border-collapse:collapse; font-size:12px; }
    .analysis-table th { position:sticky; top:0; z-index:1; padding:9px 10px; background:#f1f5f9; color:#475569; text-align:left; }
    .analysis-table td { padding:8px 10px; border-top:1px solid #edf0f5; color:#334155; vertical-align:top; }
    .analysis-table tr:hover td { background:#f8fafc; }
    .analysis-file { min-width:180px; overflow-wrap:anywhere; color:#64748b; font-family:Consolas,"Courier New",monospace; font-size:11px; }
    .analysis-rule-id { white-space:nowrap; font-family:Consolas,"Courier New",monospace; font-weight:700; }
    .analysis-rule-name { white-space:nowrap; font-family:Consolas,"Courier New",monospace; }
    .analysis-empty { padding:16px; color:#64748b; }
    .analysis-footnote { margin:10px 0 0; color:#64748b; font-size:12px; }
    .tab-panel[hidden], .repo-code[hidden], .repo-graph[hidden], .repo-view-switch[hidden],
    .repo-file[hidden], .repo-dir[hidden], .graph-note[hidden], .legend-item[hidden] { display:none; }
    .repo-layout { display:grid; grid-template-columns:minmax(240px, 320px) minmax(0, 1fr); gap:16px; height:calc(100vh - 170px); min-height:520px; }
    .repo-sidebar, .repo-viewer { display:flex; flex-direction:column; min-height:0; background:white; border:1px solid #edf0f5; border-radius:12px; box-shadow:0 4px 12px rgba(0,0,0,.06); }
    .repo-root { padding:14px 16px 8px; font-weight:800; color:#1f2937; }
    #repo-vscode[hidden] { display:none; }
    .repo-filter { margin:0 12px 10px; padding:8px 10px; border:1px solid #dbe2ea; border-radius:8px; font-size:13px; outline:none; }
    .repo-filter:focus { border-color:#3b82f6; }
    .repo-tree { flex:1; overflow:auto; padding:0 8px 12px; font-size:13px; }
    .repo-dir > summary { padding:4px 6px; border-radius:6px; color:#374151; font-weight:600; cursor:pointer; list-style:none; white-space:nowrap; }
    .repo-dir > summary::-webkit-details-marker { display:none; }
    .repo-dir > summary::before { content:"\\25B8"; display:inline-block; width:14px; color:#9ca3af; transition:transform .15s; }
    .repo-dir[open] > summary::before { transform:rotate(90deg); }
    .repo-children { margin-left:11px; padding-left:4px; border-left:1px solid #edf0f5; }
    .repo-file { position:relative; display:block; width:100%; padding:4px 6px 4px 20px; border:none; border-radius:6px; background:none; color:#374151; font-size:13px; text-align:left; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; cursor:pointer; }
    .repo-file::before { content:""; position:absolute; left:7px; top:50%; width:7px; height:7px; margin-top:-3.5px; border-radius:2px; background:#cbd5e1; }
    .repo-dir > summary:hover, .repo-file:hover { background:#f1f5f9; }
    .repo-file.active { background:#dbeafe; color:#1d4ed8; font-weight:700; }
    .repo-file.fk-robot::before { background:#22c55e; }
    .repo-file.fk-resource::before { background:#3b82f6; }
    .repo-file.fk-python::before { background:#f59e0b; }
    .repo-file.fk-data::before { background:#a855f7; }
    .repo-file { padding-right:32px; }
    .repo-file .orphan-mark { position:absolute; right:7px; top:50%; display:inline-flex; align-items:center; justify-content:center; width:16px; height:16px; margin-top:-8px; border-radius:50%; background:#b93826; color:white; font-size:11px; font-weight:800; line-height:1; }
    .repo-viewer-header { display:flex; justify-content:space-between; align-items:center; gap:12px; min-height:56px; padding:10px 16px; border-bottom:1px solid #edf0f5; }
    .repo-file-path { overflow:hidden; color:#374151; font-family:Consolas, "Courier New", monospace; font-size:13px; white-space:nowrap; text-overflow:ellipsis; }
    .repo-view-switch { display:inline-flex; padding:3px; border-radius:8px; background:#f1f5f9; }
    .repo-view-switch button { padding:6px 14px; border:none; border-radius:6px; background:none; color:#6b7280; font-weight:700; cursor:pointer; }
    .repo-view-switch button.active { background:white; color:#1f2937; box-shadow:0 1px 3px rgba(0,0,0,.12); }
    .repo-code { flex:1; overflow:auto; background:#fbfcfe; border-radius:0 0 12px 12px; font-family:Consolas, "Courier New", monospace; font-size:13px; line-height:1.55; }
    .repo-placeholder { padding:24px; color:#9ca3af; font-family:Segoe UI, Arial, sans-serif; }
    .code-line { display:flex; white-space:pre; }
    .code-line:hover { background:#f1f5f9; }
    .code-line.flash { background:#fef3c7; }
    .code-line .ln { flex:none; width:52px; padding-right:12px; border-right:1px solid #edf0f5; color:#9ca3af; text-align:right; user-select:none; }
    .code-line .lc { padding:0 16px 0 12px; }
    .tok-section { color:#7c3aed; font-weight:700; }
    .tok-comment { color:#9ca3af; font-style:italic; }
    .tok-test-def { color:#15803d; font-weight:700; }
    .tok-keyword-def { color:#1d4ed8; font-weight:700; }
    .tok-variable { color:#b45309; }
    .tok-setting { color:#be185d; }
    .tok-bdd { color:#c2410c; font-weight:600; }
    .tok-keyword { color:#cf222e; }
    .tok-string { color:#0a3069; }
    .tok-number { color:#0550ae; }
    .tok-function { color:#8250df; }
    .tok-builtin, .tok-type { color:#953800; }
    .tok-property, .tok-attr { color:#0550ae; }
    .tok-tag { color:#116329; }
    .repo-graph { flex:1; display:flex; flex-direction:column; min-height:0; }
    .graph-toolbar { display:flex; flex-wrap:wrap; align-items:center; gap:14px; padding:10px 16px; border-bottom:1px solid #edf0f5; color:#4b5563; font-size:12px; }
    .graph-legend { display:flex; flex-wrap:wrap; gap:14px; }
    .legend-item { display:inline-flex; align-items:center; gap:6px; font-weight:600; }
    .legend-item::before { content:""; width:10px; height:10px; border-radius:3px; background:var(--node-accent); }
    .graph-zoom { display:inline-flex; align-items:center; gap:4px; margin-left:auto; }
    .graph-zoom button { min-width:30px; height:28px; border:1px solid #dbe2ea; border-radius:6px; background:white; color:#374151; font-weight:700; cursor:pointer; }
    .graph-zoom button:hover { background:#f1f5f9; }
    #graph-zoom-value { min-width:44px; text-align:center; font-weight:700; }
    .graph-note { padding:6px 16px; background:#fef3c7; color:#92400e; font-size:12px; }
    .graph-canvas { position:relative; flex:1; overflow:auto; border-radius:0 0 12px 12px; background-color:#f8fafc; background-image:radial-gradient(#e2e8f0 1px, transparent 1px); background-size:18px 18px; cursor:grab; }
    .graph-canvas.dragging { cursor:grabbing; user-select:none; }
    .graph-sizer { position:relative; }
    .graph-stage { position:absolute; left:0; top:0; transform-origin:0 0; }
    .graph-stage svg { position:absolute; left:0; top:0; overflow:visible; }
    .graph-edge { fill:none; stroke:#cbd5e1; stroke-width:1.6; transition:stroke .15s, opacity .15s; }
    .graph-edge.active { stroke:#3b82f6; stroke-width:2.4; }
    .graph-edge-label { fill:#64748b; font-size:10px; font-weight:700; transition:opacity .15s; }
    .graph-node { position:absolute; display:flex; align-items:center; box-sizing:border-box; padding:0 12px; border:1px solid #e2e8f0; border-left:4px solid var(--node-accent); border-radius:10px; background:white; box-shadow:0 2px 6px rgba(15,23,42,.08); color:#1f2937; font-size:12px; font-weight:600; cursor:default; transition:box-shadow .15s, opacity .15s; }
    .graph-node.defined { cursor:pointer; }
    .graph-node.defined:hover { box-shadow:0 6px 16px rgba(15,23,42,.16); }
    .graph-node .node-label { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
    .graph-node.active { box-shadow:0 6px 16px rgba(59,130,246,.28); }
    .graph-stage.focus .graph-node:not(.active) { opacity:.25; }
    .graph-stage.focus .graph-edge:not(.active), .graph-stage.focus .graph-edge-label:not(.active) { opacity:.1; }
    .gk-test { --node-accent:#22c55e; }
    .gk-user { --node-accent:#3b82f6; }
    .gk-technical { --node-accent:#dc2626; }
    .gk-unresolved { --node-accent:#f59e0b; }
    .gk-file { --node-accent:#64748b; }
    .gk-suite { --node-accent:#22c55e; }
    .graph-node.arch-node { flex-direction:column; align-items:flex-start; justify-content:center; gap:4px; cursor:pointer; }
    .graph-node.arch-node .node-label { max-width:100%; }
    .graph-node.pinned { box-shadow:0 0 0 2px #3b82f6, 0 6px 16px rgba(59,130,246,.28); }
    .node-meta { display:flex; align-items:center; gap:6px; max-width:100%; overflow:hidden; color:#64748b; font-size:11px; font-weight:600; white-space:nowrap; }
    .node-flag, .arch-chip { padding:1px 7px; border-radius:999px; font-size:10px; font-weight:700; }
    .flag-orphan { background:#fef3c7; color:#92400e; }
    .repo-orphan-note, .repo-duplicate-note { display:flex; align-items:center; gap:10px; flex:none; padding:8px 16px; font-family:Segoe UI, Arial, sans-serif; font-size:12px; font-weight:500; }
    .repo-orphan-note { border-bottom:1px solid #f2cf75; background:#fffbeb; color:#92400e; }
    .repo-duplicate-note { border-bottom:1px solid #f2b8ac; background:#fff1ed; color:#8f2418; }
    .repo-orphan-note .orphan-mark, .repo-duplicate-note .orphan-mark { display:inline-flex; flex:none; align-items:center; justify-content:center; width:20px; height:20px; border-radius:50%; color:white; font-size:13px; font-weight:800; }
    .repo-orphan-note .orphan-mark { background:#b7791f; }
    .repo-duplicate-note .orphan-mark { background:#b93826; }
    .repo-duplicate-keyword { color:#b91c1c; font-weight:800; }
    .flag-cycle { background:#fee2e2; color:#b91c1c; }
    .flag-unused { background:#ffedd5; color:#c2410c; }
    .graph-edge.edge-cycle { stroke:#ef4444; stroke-dasharray:6 4; }
    .graph-edge.edge-unused { stroke:#f59e0b; stroke-dasharray:3 4; }
    .arch-alerts { display:flex; flex-wrap:wrap; align-items:center; gap:10px; padding:8px 16px; border-bottom:1px solid #edf0f5; color:#4b5563; font-size:12px; }
    .arch-alerts[hidden], .arch-chip[hidden] { display:none; }
    .arch-alerts label { display:inline-flex; align-items:center; gap:6px; font-weight:600; cursor:pointer; }
    .arch-chip { font-size:11px; }
    .arch-hint { margin-left:auto; color:#9ca3af; }
    .repo-arch-button { margin:0 12px 10px; padding:8px 10px; border:1px solid #c7d2fe; border-radius:8px; background:#eef2ff; color:#3730a3; font-weight:700; text-align:left; cursor:pointer; }
    .repo-arch-button:hover { background:#e0e7ff; }
    .repo-arch-button.active { border-color:#3730a3; background:#3730a3; color:white; }
    .gk-resource { --node-accent:#8b5cf6; }
    .gk-library { --node-accent:#e11d48; }
    .gk-variables { --node-accent:#0891b2; }
    .gk-variable { --node-accent:#db2777; }
    .repo-media { display:flex; align-items:center; justify-content:center; min-height:100%; padding:24px; box-sizing:border-box; background:repeating-conic-gradient(#f1f5f9 0 25%, #ffffff 0 50%) 0 0 / 20px 20px; }
    .repo-media img { max-width:100%; height:auto; box-shadow:0 4px 16px rgba(15,23,42,.15); }
    .repo-pdf { height:100%; }
    .repo-pdf iframe { display:block; width:100%; height:100%; border:0; }
    .repo-sheet { display:flex; flex-direction:column; height:100%; background:white; font-family:Calibri, "Segoe UI", Arial, sans-serif; }
    .excel-bar { display:flex; align-items:stretch; border-bottom:1px solid #d4d4d4; background:white; font-size:13px; }
    .excel-name { width:96px; padding:6px 8px; border-right:1px solid #d4d4d4; color:#1f2937; }
    .excel-fx { padding:6px 12px; border-right:1px solid #d4d4d4; color:#6b7280; font-family:Cambria, Georgia, serif; font-style:italic; }
    .excel-formula { flex:1; padding:6px 10px; overflow:hidden; color:#1f2937; white-space:nowrap; text-overflow:ellipsis; }
    .sheet-body { flex:1; overflow:auto; background:white; }
    .excel-grid { border-collapse:separate; border-spacing:0; table-layout:fixed; color:#000; font-size:14.67px; }
    .excel-grid td { height:20px; padding:0 3px; box-sizing:border-box; border-right:1px solid #e1e1e1; border-bottom:1px solid #e1e1e1; overflow:hidden; white-space:nowrap; vertical-align:bottom; cursor:cell; }
    .excel-grid.no-grid td { border-color:transparent; }
    .excel-grid th { padding:0 4px; border-right:1px solid #d4d4d4; border-bottom:1px solid #d4d4d4; background:#f5f5f5; color:#444; font-size:12px; font-weight:400; text-align:center; }
    .excel-grid thead th { position:sticky; top:0; z-index:2; height:22px; }
    .excel-grid tbody th { position:sticky; left:0; z-index:1; }
    .excel-grid thead th:first-child { left:0; z-index:3; }
    .excel-grid th.current { background:#d3f0e0; color:#107c41; font-weight:700; border-bottom-color:#107c41; }
    .excel-grid td.selected { outline:2px solid #107c41; outline-offset:-2px; }
    .sheet-tabs { display:flex; gap:0; padding:0 10px; overflow-x:auto; border-top:1px solid #d4d4d4; background:#f3f3f3; border-radius:0 0 12px 12px; }
    .sheet-tabs button { padding:6px 18px; border:none; border-bottom:3px solid transparent; background:none; color:#444; font-family:inherit; font-size:13px; white-space:nowrap; cursor:pointer; }
    .sheet-tabs button:hover { background:#e8e8e8; }
    .sheet-tabs button.active { border-bottom-color:#107c41; background:white; color:#107c41; font-weight:700; }
    .repo-view-switch button[hidden], .repo-preview[hidden], .repo-back[hidden], .goto-code[hidden] { display:none; }
    .goto-code { display:inline-flex; flex:none; align-items:center; justify-content:center; width:22px; height:22px; margin-left:6px; padding:0; border:1px solid #dbe2ea; border-radius:6px; background:white; color:#64748b; vertical-align:middle; cursor:pointer; }
    .goto-code:hover { border-color:#93c5fd; background:#eff6ff; color:#1d4ed8; }
    .goto-code svg { width:14px; height:14px; fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
    .callout-actions { display:inline-flex; align-items:center; gap:6px; }
    .artifact-embedded { margin-left:8px; padding:1px 7px; border-radius:999px; background:#dcfce7; color:#15803d; font-size:11px; font-weight:700; }
    .callout-actions .goto-code { width:30px; height:30px; margin:0; }
    .repo-viewer-title { display:flex; align-items:center; gap:10px; min-width:0; }
    .repo-back { flex:none; padding:5px 12px; border:1px solid #bfdbfe; border-radius:8px; background:#eff6ff; color:#1d4ed8; font-weight:700; cursor:pointer; }
    .repo-back:hover { background:#dbeafe; }
    .repo-preview { flex:1; overflow:auto; border-radius:0 0 12px 12px; background:white; }
    .repo-html-frame { display:block; width:100%; height:100%; border:0; background:white; }
    .md-body { max-width:900px; margin:0 auto; padding:28px 36px; color:#1f2328; font-family:-apple-system, "Segoe UI", Helvetica, Arial, sans-serif; font-size:15px; line-height:1.6; word-wrap:break-word; }
    .md-body > :first-child { margin-top:0; }
    .md-body h1, .md-body h2 { padding-bottom:.3em; border-bottom:1px solid #d1d9e0; }
    .md-body h1, .md-body h2, .md-body h3, .md-body h4, .md-body h5, .md-body h6 { margin:24px 0 16px; font-weight:600; line-height:1.25; }
    .md-body h1 { font-size:2em; } .md-body h2 { font-size:1.5em; } .md-body h3 { font-size:1.25em; }
    .md-body p, .md-body ul, .md-body ol, .md-body blockquote, .md-body table, .md-body pre { margin:0 0 16px; }
    .md-body ul, .md-body ol { padding-left:2em; }
    .md-body li + li { margin-top:4px; }
    .md-body li > ul, .md-body li > ol { margin:4px 0 0; }
    .md-body a { color:#0969da; text-decoration:none; }
    .md-body a:hover { text-decoration:underline; }
    .md-body code { padding:.2em .4em; border-radius:6px; background:#eff1f3; font-family:Consolas, "Courier New", monospace; font-size:85%; }
    .md-body pre { padding:16px; overflow:auto; border-radius:6px; background:#f6f8fa; line-height:1.45; }
    .md-body pre code { padding:0; background:none; font-size:13px; }
    .md-body blockquote { padding:0 1em; border-left:.25em solid #d1d9e0; color:#59636e; }
    .md-body table { display:block; width:max-content; max-width:100%; overflow:auto; border-collapse:collapse; }
    .md-body th, .md-body td { padding:6px 13px; border:1px solid #d1d9e0; }
    .md-body th { font-weight:600; }
    .md-body tr:nth-child(2n) { background:#f6f8fa; }
    .md-body hr { height:.25em; margin:24px 0; border:0; background:#d1d9e0; }
    .md-body img { max-width:100%; }
    .md-body input[type=checkbox] { margin:0 .3em 0 -1.3em; vertical-align:middle; }
    .md-body li:has(> input[type=checkbox]) { list-style:none; }
    </style>
"""


_REPO_SCRIPT = r"""
    <script>
    const REPO_DATA = JSON.parse(document.getElementById("repo-data").textContent);
    const repoState = {path: null, view: "code", docView: "preview", viewKey: "view", current: "code", history: [], zoom: 1};
    const SVG_NS = "http://www.w3.org/2000/svg";
    const GRAPH = {nodeWidth: 230, nodeHeight: 38, columnGap: 90, rowGap: 14, padding: 28};
    const ROBOT_TOKEN = /(\$\{[^}]*\}|@\{[^}]*\}|&\{[^}]*\}|%\{[^}]*\}|\[[A-Za-z ]+\])/;
    const byName = (a, b) => a.localeCompare(b, undefined, {sensitivity: "base"});

    function repoText(key){
        return (I18N[document.documentElement.lang] || I18N["en"])[key] || I18N["en"][key];
    }

    function repoPlaceholder(key){
        const message = document.createElement("div");
        message.className = "repo-placeholder";
        message.dataset.i18n = key;
        message.textContent = repoText(key);
        return message;
    }

    function showReportTab(tab){
        for(const panel of document.querySelectorAll(".tab-panel")) panel.hidden = panel.id !== `tab-${tab}`;
        for(const button of document.querySelectorAll(".report-tab")) button.classList.toggle("active", button.dataset.tab === tab);
        if(tab === "repo"){
            if(!document.getElementById("repo-tree").childElementCount) renderRepoTree();
            openArchitecture();
        }
    }

    function filterAnalysisFindings(){
        const query = document.getElementById("analysis-search").value.trim().toLowerCase();
        const severity = document.getElementById("analysis-severity").value;
        let visible = 0;
        for(const row of document.querySelectorAll("#analysis-findings tbody tr")){
            const matches = (!query || row.dataset.search.includes(query)) && (!severity || row.dataset.severity === severity);
            row.hidden = !matches;
            if(matches) visible++;
        }
        document.getElementById("analysis-findings-count").textContent = `${visible} / ${document.querySelectorAll("#analysis-findings tbody tr").length}`;
    }

    function filterAnalysisFromChip(button){
        document.getElementById("analysis-search").value = button.dataset.analysisQuery || "";
        document.getElementById("analysis-severity").value = button.dataset.analysisSeverity || "";
        filterAnalysisFindings();
        document.getElementById("analysis-findings-intro").scrollIntoView({behavior:"smooth", block:"start"});
    }

    function activateAnalysisKpi(button){
        const action = button.dataset.analysisAction;
        if(action === "findings"){
            document.getElementById("analysis-search").value = "";
            document.getElementById("analysis-severity").value = button.dataset.analysisSeverity || "";
            filterAnalysisFindings();
            document.getElementById("analysis-findings-intro").scrollIntoView({behavior:"smooth", block:"start"});
            return;
        }
        const target = document.getElementById(`analysis-rec-${action}`);
        if(!target) return;
        const details = target.querySelector("details");
        if(details) details.open = true;
        target.scrollIntoView({behavior:"smooth", block:"center"});
    }

    function repoFileKind(name){
        const extension = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
        if(extension === "robot") return "fk-robot";
        if(extension === "resource") return "fk-resource";
        if(extension === "py") return "fk-python";
        if(["yml", "yaml", "json", "csv", "xlsx", "xls", "xml"].includes(extension)) return "fk-data";
        return "fk-other";
    }

    function renderRepoTree(){
        const root = {dirs: {}, files: []};
        for(const file of REPO_DATA.files){
            const parts = file.path.split("/");
            let node = root;
            for(const part of parts.slice(0, -1)){
                if(!node.dirs[part]) node.dirs[part] = {dirs: {}, files: []};
                node = node.dirs[part];
            }
            node.files.push({name: parts[parts.length - 1], file});
        }
        const tree = document.getElementById("repo-tree");
        tree.replaceChildren();
        appendRepoNode(root, tree, 0);
    }

    function appendRepoNode(node, container, depth){
        for(const name of Object.keys(node.dirs).sort(byName)){
            const folder = document.createElement("details");
            folder.className = "repo-dir";
            folder.open = depth === 0;
            const summary = document.createElement("summary");
            summary.textContent = name;
            const children = document.createElement("div");
            children.className = "repo-children";
            appendRepoNode(node.dirs[name], children, depth + 1);
            folder.append(summary, children);
            container.appendChild(folder);
        }
        for(const item of node.files.sort((a, b) => byName(a.name, b.name))){
            const button = document.createElement("button");
            button.type = "button";
            button.className = `repo-file ${repoFileKind(item.name)}`;
            button.appendChild(document.createTextNode(item.name));
            const warnings = [];
            if(item.file.orphan) warnings.push(repoText("orphan_resource_hint"));
            for(const duplicate of item.file.duplicate_keywords || []){
                warnings.push(`${duplicate.name}: ${repoText("keyword_collision").replace("{files}", duplicate.files.join(", "))}`);
            }
            if(warnings.length){
                const marker = document.createElement("span");
                marker.className = "orphan-mark";
                marker.textContent = "!";
                marker.title = warnings.join("\n");
                button.appendChild(marker);
            }
            button.title = item.file.path;
            button.dataset.path = item.file.path;
            button.addEventListener("click", () => openRepoFile(item.file.path));
            container.appendChild(button);
        }
    }

    function filterRepoTree(query){
        const needle = query.trim().toLowerCase();
        for(const button of document.querySelectorAll("#repo-tree .repo-file")){
            button.hidden = Boolean(needle) && !button.dataset.path.toLowerCase().includes(needle);
        }
        for(const folder of document.querySelectorAll("#repo-tree .repo-dir")){
            const visible = [...folder.querySelectorAll(".repo-file")].some(button => !button.hidden);
            folder.hidden = !visible;
            if(needle) folder.open = visible;
        }
    }

    function openRepoFile(path){
        if(path === ARCHITECTURE) return openArchitecture();
        const file = REPO_DATA.files.find(item => item.path === path);
        if(!file) return;
        document.getElementById("repo-arch-button").classList.remove("active");
        document.getElementById("arch-alerts").hidden = true;
        repoState.path = path;
        for(const button of document.querySelectorAll("#repo-tree .repo-file")){
            button.classList.toggle("active", button.dataset.path === path);
        }
        document.getElementById("repo-file-path").textContent = path;
        document.getElementById("repo-file-path").classList.toggle("orphan-file-path", Boolean(file.orphan));
        const previewable = typeof file.content === "string" && (file.office || /\.(html?|md|markdown|csv|tsv)$/i.test(path));
        const views = file.office ? ["preview"] : file.graph ? ["code", "graph"] : previewable ? ["preview", "code"] : [];
        document.getElementById("repo-view-switch").hidden = !views.length;
        for(const button of document.querySelectorAll("#repo-view-switch button")) button.hidden = !views.includes(button.dataset.view);
        renderRepoCode(file);
        if(file.graph) renderRepoGraph(file.graph);
        document.getElementById("repo-preview").replaceChildren();
        if(previewable) renderRepoPreview(file);
        repoState.viewKey = previewable ? "docView" : "view";
        applyRepoView(!views.length ? "code" : views.includes(repoState[repoState.viewKey]) ? repoState[repoState.viewKey] : views[0]);
    }

    function applyRepoView(view){
        repoState.current = view;
        document.getElementById("repo-code").hidden = view !== "code";
        document.getElementById("repo-graph").hidden = view !== "graph";
        document.getElementById("repo-preview").hidden = view !== "preview";
        for(const button of document.querySelectorAll("#repo-view-switch button")){
            button.classList.toggle("active", button.dataset.view === view);
        }
    }

    function setRepoView(view){
        repoState[repoState.viewKey] = view;
        applyRepoView(view);
    }

    function pushRepoHistory(){
        const canvas = document.getElementById("graph-canvas");
        const code = document.getElementById("repo-code");
        const preview = document.getElementById("repo-preview");
        repoState.history.push({
            path: repoState.path, view: repoState.current,
            graph: [canvas.scrollLeft, canvas.scrollTop], code: code.scrollTop, preview: preview.scrollTop,
        });
        document.getElementById("repo-back").hidden = false;
    }

    function goBackRepo(){
        const entry = repoState.history.pop();
        document.getElementById("repo-back").hidden = !repoState.history.length;
        if(!entry) return;
        if(entry.audit){
            showReportTab(entry.tab || "audit");
            window.scrollTo(0, entry.scroll);
            return;
        }
        if(entry.path !== repoState.path) openRepoFile(entry.path);
        setRepoView(entry.view);
        const canvas = document.getElementById("graph-canvas");
        [canvas.scrollLeft, canvas.scrollTop] = entry.graph;
        document.getElementById("repo-code").scrollTop = entry.code;
        document.getElementById("repo-preview").scrollTop = entry.preview;
    }

    document.addEventListener("keydown", event => {
        if(event.altKey && event.key === "ArrowLeft" && !document.getElementById("tab-repo").hidden && repoState.history.length){
            event.preventDefault();
            goBackRepo();
        }
    });

    function repoKeywordTarget(name, source){
        const key = name.split(".").pop().replace(/[\s_]+/g, "").toLowerCase();
        const sources = REPO_DATA.keywordSources[key] || [];
        return sources.find(target => target[0] === source) || REPO_DATA.keywords[key];
    }

    window.addEventListener("message", event => {
        const frame = document.querySelector("#repo-preview iframe");
        if(!frame || event.source !== frame.contentWindow || !event.data || typeof event.data.rfRepoLink !== "string") return;
        const [target, ...hash] = event.data.rfRepoLink.split("#");
        let path;
        try {
            path = resolveRepoPath(repoState.path, target.split("?")[0]);
        } catch(error){
            return;
        }
        if(!REPO_DATA.files.some(file => file.path === path)) return;
        pushRepoHistory();
        repoState.pendingHash = hash.length ? `#${hash.join("#")}` : "";
        openRepoFile(path);
    });

    for(const button of document.querySelectorAll(".goto-code[data-goto-keyword]")){
        button.hidden = !repoKeywordTarget(button.dataset.gotoKeyword);
    }

    document.addEventListener("click", event => {
        const button = event.target.closest(".analysis-location[data-analysis-path]");
        if(!button) return;
        event.preventDefault();
        const path = button.dataset.analysisPath;
        if(!REPO_DATA.files.some(file => file.path === path)) return;
        const scroll = window.scrollY;
        const originTab = document.querySelector(".report-tab.active")?.dataset.tab || "audit";
        showReportTab("repo");
        repoState.history.push({audit: true, tab: originTab, scroll});
        document.getElementById("repo-back").hidden = false;
        openRepoFile(path);
        setRepoView("code");
        const lineNumber = Number(button.dataset.analysisLine);
        if(lineNumber){
            const row = [...document.querySelectorAll("#repo-code .code-line")]
                .find(item => Number(item.dataset.line) === lineNumber);
            if(row){
                row.scrollIntoView({block: "center"});
                row.classList.add("flash");
                setTimeout(() => row.classList.remove("flash"), 1600);
            }
        }
        window.scrollTo(0, 0);
    }, true);

    // Capture phase so the icon never toggles the surrounding summary or header.
    document.addEventListener("click", event => {
        const button = event.target.closest(".goto-code");
        if(!button) return;
        event.preventDefault();
        event.stopPropagation();
        const target = button.dataset.gotoKeyword ? repoKeywordTarget(button.dataset.gotoKeyword, button.dataset.gotoSource) : [button.dataset.gotoPath, button.dataset.gotoName];
        if(!target || !REPO_DATA.files.some(file => file.path === target[0])) return;
        const scroll = window.scrollY;
        const originTab = document.querySelector(".report-tab.active")?.dataset.tab || "audit";
        showReportTab("repo");
        repoState.history.push({audit: true, tab: originTab, scroll});
        document.getElementById("repo-back").hidden = false;
        openRepoFile(target[0]);
        setRepoView("code");
        if(target[1]) revealDefinition(target[1]);
        window.scrollTo(0, 0);
    }, true);

    function appendToken(parent, text, className){
        const span = document.createElement("span");
        if(className) span.className = className;
        span.textContent = text;
        parent.appendChild(span);
    }

    function appendRobotCells(parent, text){
        for(const part of text.split(ROBOT_TOKEN)){
            if(!part) continue;
            const className = /^[$@&%]\{/.test(part) ? "tok-variable" : /^\[[A-Za-z ]+\]$/.test(part) ? "tok-setting" : "";
            appendToken(parent, part, className);
        }
    }

    const ROBOT_BDD = /^(\s+(?:[$@&]\{[^}]*\}\s*=?\s{2,})?)((?:ou bien )?(?:given that|given|when|then|and|but|[ée]tant donn[ée]e?s?(?: que)?|soit|lorsque|quand|alors|mais|et|ou)(?=\s))/i;

    function highlightRobotLine(line, target, state){
        const trimmed = line.trim();
        if(trimmed.startsWith("***")){
            state.section = trimmed.replace(/\*/g, "").trim().toLowerCase();
            appendToken(target, line, "tok-section");
            return;
        }
        if(trimmed.startsWith("#")){
            appendToken(target, line, "tok-comment");
            return;
        }
        const topLevel = line && !/^\s/.test(line);
        if(topLevel && /test case|task|keyword/.test(state.section)){
            appendToken(target, line, state.section.includes("keyword") ? "tok-keyword-def" : "tok-test-def");
            return;
        }
        const setting = topLevel && state.section.includes("setting") ? line.match(/^(\S(?:.*?\S)?)(?=\s{2,}|\t|$)/) : null;
        if(setting){
            appendToken(target, setting[1], "tok-setting");
            appendRobotCells(target, line.slice(setting[1].length));
            return;
        }
        const bdd = /test case|task|keyword/.test(state.section) ? line.match(ROBOT_BDD) : null;
        if(bdd){
            appendToken(target, bdd[1], "");
            appendToken(target, bdd[2], "tok-bdd");
            appendRobotCells(target, line.slice(bdd[0].length));
            return;
        }
        appendRobotCells(target, line);
    }

    const CODE_LANGS = (() => {
        const words = text => new Set(text.split(" "));
        const cLike = {line: ["//"], block: [["/*", "*/"]], strings: ['"', "'"], types: true};
        const jsKeywords = "break case catch class const continue debugger default delete do else export extends finally for function if import in instanceof let new return super switch throw try typeof var void while with yield async await of static get set from as";
        const js = {...cLike, strings: ['"', "'", "`"], keywords: words(jsKeywords),
            constants: words("true false null undefined NaN Infinity this"),
            builtins: words("console window document Math JSON Object Array String Number Boolean Promise Map Set Date RegExp Error Symbol require module exports process globalThis")};
        const values = {line: ["#"], hashNeedsSpace: true, strings: ['"', "'"], functions: false,
            constants: words("true false null yes no on off True False Null TRUE FALSE NULL ~"),
            extra: [[/^\$\{[^}]*\}/, "tok-variable"], [/^[&*][\w-]+/, "tok-variable"]]};
        return {
            python: {line: ["#"], multi: ['\"\"\"', "'''"], strings: ['"', "'"], types: true,
                keywords: words("and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case"),
                constants: words("True False None self cls"),
                builtins: words("print len range str int float bool dict list set tuple bytes open isinstance issubclass super type enumerate zip map filter sorted reversed any all min max sum abs repr getattr setattr hasattr iter next object property staticmethod classmethod Exception ValueError TypeError KeyError"),
                extra: [[/^@[\w.]+/, "tok-function"]]},
            javascript: js,
            typescript: {...js, keywords: words(`${jsKeywords} interface type enum implements namespace declare abstract private protected public readonly keyof infer is satisfies`),
                builtins: new Set([...js.builtins, "any", "unknown", "never", "string", "number", "boolean", "void", "object"])},
            json: {strings: ['"'], keyStrings: true, functions: false, constants: words("true false null")},
            java: {...cLike, constants: words("true false null this"), extra: [[/^@\w+/, "tok-function"]],
                keywords: words("abstract assert boolean break byte case catch char class const continue default do double else enum extends final finally float for goto if implements import instanceof int interface long native new package private protected public return short static strictfp super switch synchronized throw throws transient try void volatile while var record yield def")},
            kotlin: {...cLike, multi: ['\"\"\"'], constants: words("true false null this"), extra: [[/^@\w+/, "tok-function"]],
                keywords: words("as break class continue do else for fun if in interface is object package return super throw try typealias typeof val var when while by catch constructor data enum finally get import init internal open override private protected public sealed set companion lateinit suspend")},
            csharp: {...cLike, directive: /^\s*#\s*\w+/, constants: words("true false null this"), extra: [[/^\[\w+/, "tok-function"]],
                keywords: words("abstract as base bool break byte case catch char checked class const continue decimal default delegate do double else enum event explicit extern finally fixed float for foreach goto if implicit in int interface internal is lock long namespace new object operator out override params private protected public readonly record ref return sbyte sealed short sizeof stackalloc static string struct switch throw try typeof uint ulong unchecked unsafe ushort using var virtual void volatile while async await get set")},
            c: {...cLike, directive: /^\s*#\s*\w+/, constants: words("true false NULL nullptr this"),
                keywords: words("auto break case char const continue default do double else enum extern float for goto if inline int long register return short signed sizeof static struct switch typedef union unsigned void volatile while class namespace template typename public private protected virtual override new delete using bool try catch throw")},
            go: {...cLike, strings: ['"', "'", "`"], constants: words("true false nil iota"),
                keywords: words("break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var"),
                builtins: words("append cap close complex copy delete imag len make new panic print println real recover string int int64 float64 bool byte rune error any")},
            rust: {...cLike, constants: words("true false None Some Ok Err self Self"), extra: [[/^\w+!/, "tok-function"], [/^#!?\[[^\]]*\]/, "tok-function"]],
                keywords: words("as async await break const continue crate dyn else enum extern fn for if impl in let loop match mod move mut pub ref return static struct super trait type unsafe use where while")},
            php: {...cLike, line: ["//", "#"], constants: words("true false null TRUE FALSE NULL"), extra: [[/^\$\w+/, "tok-variable"]],
                keywords: words("abstract and array as break case catch class clone const continue declare default do echo else elseif empty extends final finally fn for foreach function global if implements include include_once instanceof interface isset list match namespace new or print private protected public readonly require require_once return static switch throw trait try unset use var while yield")},
            ruby: {line: ["#"], strings: ['"', "'"], types: true, constants: words("true false nil self"), extra: [[/^@{1,2}\w+|^\$\w+/, "tok-variable"], [/^:\w+/, "tok-number"]],
                keywords: words("alias and begin break case class def do else elsif end ensure for if in module next not or redo rescue retry return super then undef unless until when while yield require attr_accessor attr_reader puts")},
            sql: {line: ["--"], block: [["/*", "*/"]], strings: ["'", '"'], caseInsensitive: true, constants: words("null true false"),
                keywords: words("select from where and or not insert into values update set delete create table alter drop index view join inner left right outer full cross on as group by order having limit offset union all distinct case when then else end is like in between exists primary key foreign references default unique check constraint begin commit rollback transaction grant revoke with returning desc asc top procedure function trigger declare return if exec execute"),
                builtins: words("count sum avg min max coalesce cast convert upper lower substring trim now getdate")},
            shell: {line: ["#"], hashNeedsSpace: true, strings: ['"', "'"], extra: [[/^\$\{[^}]*\}|^\$\w+|^\$[@#?*!$0-9]/, "tok-variable"]],
                keywords: words("if then else elif fi for while until do done case esac in function return local export source alias unset readonly shift exit break continue echo cd set sudo")},
            powershell: {line: ["#"], block: [["<#", "#>"]], strings: ['"', "'"], caseInsensitive: true, constants: words("$true $false $null"),
                keywords: words("begin break catch class continue data do dynamicparam else elseif end exit filter finally for foreach from function if in param process return switch throw trap try until using var while"),
                extra: [[/^\$(true|false|null)\b/i, "tok-number"], [/^\$\{[^}]*\}|^\$[\w:]+/, "tok-variable"], [/^-(eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|notcontains|in|notin|and|or|not|xor|replace|split|join|is|isnot|f)\b/i, "tok-keyword"], [/^[A-Za-z]+-[A-Za-z]+/, "tok-function"], [/^\[[\w.]+\]/, "tok-type"]]},
            batch: {lineComment: /^\s*(@?rem\b|::)/i, strings: ['"'], caseInsensitive: true, functions: false, extra: [[/^%[^%\s]+%|^%~?\w|^!\w+!/, "tok-variable"], [/^:\w+/, "tok-function"]],
                keywords: words("echo set if else for in do goto call exit not exist errorlevel defined setlocal endlocal enabledelayedexpansion pause shift start cd copy del mkdir rmdir off on")},
            docker: {line: ["#"], strings: ['"', "'"], functions: false, extra: [[/^\$\{[^}]*\}|^\$\w+/, "tok-variable"]],
                keywords: words("FROM RUN CMD LABEL EXPOSE ENV ADD COPY ENTRYPOINT VOLUME USER WORKDIR ARG ONBUILD STOPSIGNAL HEALTHCHECK SHELL AS")},
            gherkin: {line: ["#"], strings: ['"'], functions: false, extra: [[/^<[^>]+>/, "tok-variable"], [/^@\S+/, "tok-function"]],
                keywords: words("Feature Scenario Outline Background Examples Scenarios Rule Given When Then And But Fonctionnalité Scénario Contexte Exemples Soit Etant Étant donné Quand Alors Et Mais")},
            yaml: {...values, lineComment: /^\s*#/, keyPrefix: /^(\s*(?:-\s+)?)([^\s#'"-][^#]*?|"[^"]*"|'[^']*')(\s*:)(?=\s|$)/},
            ini: {...values, line: [], lineComment: /^\s*[;#]/, section: /^\s*\[.*\]\s*$/, keyPrefix: /^(\s*)([^=:\s\[][^=:]*?)(\s*[=:])/},
            markup: {block: [["<!--", "-->"], ["<![CDATA[", "]]>"]], markup: true},
            css: {block: [["/*", "*/"]], strings: ['"', "'"], css: true, functions: false, word: /^-?[A-Za-z_][\w-]*/,
                extra: [[/^@[\w-]+/, "tok-keyword"], [/^#[\da-fA-F]{3,8}\b/, "tok-number"], [/^!important/, "tok-keyword"]]},
            markdown: {markdown: true},
        };
    })();

    const CODE_EXTENSIONS = {
        py: "python", pyw: "python", pyi: "python", js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "javascript",
        ts: "typescript", tsx: "typescript", json: "json", jsonc: "json", ipynb: "json", har: "json",
        java: "java", groovy: "java", gradle: "java", scala: "java", dart: "java", swift: "java", kt: "kotlin", kts: "kotlin",
        cs: "csharp", c: "c", h: "c", cpp: "c", cc: "c", cxx: "c", hpp: "c", go: "go", rs: "rust", php: "php", rb: "ruby",
        sql: "sql", sh: "shell", bash: "shell", zsh: "shell", ksh: "shell", ps1: "powershell", psm1: "powershell", psd1: "powershell",
        bat: "batch", cmd: "batch", feature: "gherkin", yml: "yaml", yaml: "yaml",
        ini: "ini", cfg: "ini", conf: "ini", toml: "ini", properties: "ini", env: "ini", editorconfig: "ini",
        gitignore: "ini", gitattributes: "ini", dockerignore: "ini", npmrc: "ini", pylintrc: "ini", flake8: "ini",
        xml: "markup", html: "markup", htm: "markup", xhtml: "markup", svg: "markup", xsd: "markup", xsl: "markup", xslt: "markup",
        vue: "markup", jmx: "markup", wsdl: "markup", csproj: "markup", resx: "markup", config: "markup", plist: "markup",
        css: "css", scss: "css", sass: "css", less: "css", md: "markdown", markdown: "markdown",
    };

    function codeLanguage(path){
        const name = path.split("/").pop().toLowerCase();
        if(name === "dockerfile" || name.startsWith("dockerfile.") || name.endsWith(".dockerfile")) return "docker";
        if(name === "makefile" || name === "jenkinsfile") return name === "makefile" ? "shell" : "java";
        return CODE_EXTENSIONS[name.includes(".") ? name.split(".").pop() : ""] || null;
    }

    function highlightMarkdownLine(line, state, emit){
        if(/^\s*(```|~~~)/.test(line)){
            state.fence = !state.fence;
            emit(line, "tok-string");
            return;
        }
        if(state.fence) return emit(line, "tok-string");
        if(/^\s*#{1,6}\s/.test(line)) return emit(line, "tok-keyword-def");
        if(/^\s*>/.test(line)) return emit(line, "tok-comment");
        const list = line.match(/^(\s*)([-*+]|\d+[.)])(\s+)/);
        if(list){
            emit(list[1], "");
            emit(list[2], "tok-keyword");
            emit(list[3], "");
        }
        for(const part of line.slice(list ? list[0].length : 0).split(/(`[^`]+`|\*\*[^*]+\*\*|!?\[[^\]]*\]\([^)]*\))/)){
            emit(part, part.startsWith("`") ? "tok-string" : part.startsWith("**") ? "tok-keyword" : /^!?\[/.test(part) ? "tok-function" : "");
        }
    }

    function highlightCode(line, language, state, target){
        let plain = "";
        const flush = () => {
            if(plain) target.appendChild(document.createTextNode(plain));
            plain = "";
        };
        const emit = (text, className) => {
            if(!text) return;
            if(!className){
                plain += text;
                return;
            }
            flush();
            appendToken(target, text, className);
        };
        const spec = CODE_LANGS[language];
        // Very long lines (minified files) would make per-character scanning too slow.
        if(line.length > 5000) return emit(line, ""), flush();
        if(spec.markdown) return highlightMarkdownLine(line, state, emit), flush();
        let pos = 0;
        let match;
        if(!state.close){
            if(spec.lineComment && spec.lineComment.test(line)) return emit(line, "tok-comment"), flush();
            if(spec.section && spec.section.test(line)) return emit(line, "tok-section"), flush();
            if(spec.keyPrefix && (match = line.match(spec.keyPrefix))){
                emit(match[1], "");
                emit(match[2], "tok-property");
                emit(match[3], "");
                pos = match[0].length;
            } else if(spec.directive && (match = line.match(spec.directive))){
                emit(match[0], "tok-keyword");
                pos = match[0].length;
            }
        }
        while(pos < line.length){
            if(state.close){
                const end = line.indexOf(state.close, pos);
                const stop = end < 0 ? line.length : end + state.close.length;
                emit(line.slice(pos, stop), state.closeClass);
                pos = stop;
                if(end >= 0) state.close = null;
                continue;
            }
            const text = line.slice(pos);
            const opener = (spec.block || []).find(([open]) => text.startsWith(open))
                || (spec.multi || []).filter(quote => text.startsWith(quote)).map(quote => [quote, quote, "tok-string"])[0];
            if(opener){
                state.close = opener[1];
                state.closeClass = opener[2] || "tok-comment";
                emit(opener[0], state.closeClass);
                pos += opener[0].length;
                continue;
            }
            if(spec.markup){
                if(state.inTag){
                    match = text.match(/^\??\/?>/) || text.match(/^[\w:.@-]+/) || text.match(/^("[^"]*"?|'[^']*'?)/);
                    if(match){
                        emit(match[0], /^\??\/?>/.test(match[0]) ? "tok-tag" : /^["']/.test(match[0]) ? "tok-string" : "tok-attr");
                        if(match[0].endsWith(">")) state.inTag = false;
                        pos += match[0].length;
                    } else emit(line[pos++], "");
                    continue;
                }
                if((match = text.match(/^<[\/!?]?[\w:.-]+/))){
                    emit(match[0], "tok-tag");
                    state.inTag = true;
                } else if((match = text.match(/^&#?\w+;/))){
                    emit(match[0], "tok-number");
                } else {
                    emit(line[pos++], "");
                    continue;
                }
                pos += match[0].length;
                continue;
            }
            const comment = (spec.line || []).find(marker => text.startsWith(marker)
                && (marker !== "#" || !spec.hashNeedsSpace || pos === 0 || /\s/.test(line[pos - 1])));
            if(comment){
                emit(text, "tok-comment");
                break;
            }
            const quote = (spec.strings || []).find(item => text.startsWith(item));
            if(quote){
                let end = pos + quote.length;
                while(end < line.length && !line.startsWith(quote, end)) end += line[end] === "\\" ? 2 : 1;
                end = Math.min(line.length, end + quote.length);
                emit(line.slice(pos, end), spec.keyStrings && /^\s*:/.test(line.slice(end)) ? "tok-property" : "tok-string");
                pos = end;
                continue;
            }
            const extra = (spec.extra || []).map(([pattern, className]) => [text.match(pattern), className]).find(([found]) => found);
            if(extra){
                emit(extra[0][0], extra[1]);
                pos += extra[0][0].length;
                continue;
            }
            if(/[\d.]/.test(text[0]) && !/[\w$]/.test(line[pos - 1] || "") && (match = text.match(/^(0x[\da-f]+|\d[\d_]*\.?\d*(e[+-]?\d+)?|\.\d+)[a-z%]*/i))){
                emit(match[0], "tok-number");
                pos += match[0].length;
                continue;
            }
            if((match = text.match(spec.word || /^[A-Za-z_$][\w$]*/))){
                const word = match[0];
                const key = spec.caseInsensitive ? word.toLowerCase() : word;
                const after = line.slice(pos + word.length);
                let className = spec.keywords && spec.keywords.has(key) ? "tok-keyword"
                    : spec.constants && spec.constants.has(key) ? "tok-number"
                    : spec.builtins && spec.builtins.has(key) ? "tok-builtin" : "";
                if(!className && spec.css) className = state.depth > 0 ? (/^\s*:/.test(after) ? "tok-property" : "") : "tok-tag";
                if(!className && spec.functions !== false && /^\s*\(/.test(after)) className = "tok-function";
                if(!className && spec.types && /^[A-Z][a-z0-9]\w*$/.test(word)) className = "tok-type";
                emit(word, className);
                pos += word.length;
                continue;
            }
            if(spec.css && text[0] === "{") state.depth = (state.depth || 0) + 1;
            if(spec.css && text[0] === "}") state.depth = Math.max(0, (state.depth || 0) - 1);
            emit(line[pos++], "");
        }
        flush();
    }

    function renderRepoCode(file){
        const container = document.getElementById("repo-code");
        container.replaceChildren();
        if(repoState.objectUrl){
            URL.revokeObjectURL(repoState.objectUrl);
            repoState.objectUrl = null;
        }
        if(file.orphan){
            const notice = document.createElement("div");
            notice.className = "repo-orphan-note";
            const marker = document.createElement("span");
            marker.className = "orphan-mark";
            marker.textContent = "!";
            const message = document.createElement("span");
            message.textContent = repoText("orphan_resource_hint");
            notice.append(marker, message);
            container.appendChild(notice);
        }
        for(const duplicate of file.duplicate_keywords || []){
            const notice = document.createElement("div");notice.className = "repo-duplicate-note";
            const marker = document.createElement("span");marker.className = "orphan-mark";marker.textContent = "!";
            const message = document.createElement("span");
            const name = document.createElement("strong");name.className = "repo-duplicate-keyword";name.textContent = duplicate.name;
            const explanation = repoText("keyword_collision").replace("{files}", duplicate.files.join(", "));
            message.append(name, document.createTextNode(" — "+explanation));
            notice.append(marker, message);container.appendChild(notice);
        }
        if(file.media){
            renderRepoMedia(file, container);
            return;
        }
        if(file.sheets && typeof file.content !== "string"){
            renderRepoSheets(file, container);
            return;
        }
        if(typeof file.content !== "string"){
            container.appendChild(repoPlaceholder(file.binary ? "repo_binary" : "repo_too_large"));
            return;
        }
        const robot = /\.(robot|resource)$/i.test(file.path);
        const language = robot ? null : codeLanguage(file.path);
        const state = {section: ""};
        const fragment = document.createDocumentFragment();
        file.content.split(/\r?\n/).forEach((line, index) => {
            const row = document.createElement("div");
            row.className = "code-line";
            row.dataset.line = String(index + 1);
            const number = document.createElement("span");
            number.className = "ln";
            number.textContent = index + 1;
            const code = document.createElement("span");
            code.className = "lc";
            if(robot) highlightRobotLine(line, code, state);
            else if(language) highlightCode(line, language, state, code);
            else code.textContent = line;
            if(!line) code.textContent = "\u00a0";
            row.append(number, code);
            fragment.appendChild(row);
        });
        container.appendChild(fragment);
        container.scrollTop = 0;
    }

    function normalizeRobotName(text){
        return text.trim().replace(/\s+/g, " ").toLowerCase();
    }

    function renderRepoMedia(file, container){
        const bytes = Uint8Array.from(atob(file.data), char => char.charCodeAt(0));
        repoState.objectUrl = URL.createObjectURL(new Blob([bytes], {type: file.media}));
        const wrapper = document.createElement("div");
        const element = document.createElement(file.media === "application/pdf" ? "iframe" : "img");
        wrapper.className = file.media === "application/pdf" ? "repo-pdf" : "repo-media";
        element.src = repoState.objectUrl;
        element.title = file.path;
        wrapper.appendChild(element);
        container.appendChild(wrapper);
    }

    function sheetColumnName(index){
        let name = "";
        for(let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) name = String.fromCharCode(65 + (n - 1) % 26) + name;
        return name;
    }

    function appendSheetCell(row, tag, text){
        const cell = document.createElement(tag);
        cell.textContent = text;
        row.appendChild(cell);
        return cell;
    }

    function renderRepoSheets(file, container){
        if(!file.sheets.length){
            container.appendChild(repoPlaceholder("repo_binary"));
            return;
        }
        const wrapper = document.createElement("div");
        wrapper.className = "repo-sheet";
        const bar = document.createElement("div");
        bar.className = "excel-bar";
        const nameBox = document.createElement("div");
        nameBox.className = "excel-name";
        const fx = document.createElement("div");
        fx.className = "excel-fx";
        fx.textContent = "fx";
        const formula = document.createElement("div");
        formula.className = "excel-formula";
        bar.append(nameBox, fx, formula);
        const body = document.createElement("div");
        body.className = "sheet-body";
        const tabs = document.createElement("div");
        tabs.className = "sheet-tabs";
        let selection = [];
        const select = (table, cell) => {
            for(const element of selection) element.classList.remove("selected", "current");
            const row = Number(cell.dataset.row);
            const column = Number(cell.dataset.col);
            selection = [cell, table.tHead.rows[0].cells[column + 1], table.tBodies[0].rows[row].cells[0]];
            cell.classList.add("selected");
            selection[1].classList.add("current");
            selection[2].classList.add("current");
            nameBox.textContent = `${sheetColumnName(column)}${row + 1}`;
            formula.textContent = cell.textContent;
        };
        const showSheet = index => {
            [...tabs.children].forEach((button, position) => button.classList.toggle("active", position === index));
            const sheet = file.sheets[index];
            const used = Math.max(0, ...sheet.rows.map(row => row.length), ...sheet.merges.map(merge => merge[3] + 1));
            const columnCount = Math.max(used + 3, 15);
            const rowCount = Math.max(sheet.rows.length + 10, 40);
            const widths = Array.from({length: columnCount}, (_, column) => sheet.widths[column] ?? 64);
            const table = document.createElement("table");
            table.className = `excel-grid${sheet.grid ? "" : " no-grid"}`;
            table.style.width = `${widths.reduce((sum, width) => sum + width, 44)}px`;
            const columns = document.createElement("colgroup");
            for(const width of [44, ...widths]){
                const column = document.createElement("col");
                column.style.width = `${width}px`;
                columns.appendChild(column);
            }
            table.appendChild(columns);
            const head = table.createTHead().insertRow();
            appendSheetCell(head, "th", "");
            for(let column = 0; column < columnCount; column++) appendSheetCell(head, "th", sheetColumnName(column));
            const anchors = {};
            const covered = new Set();
            for(const merge of sheet.merges){
                anchors[`${merge[0]},${merge[1]}`] = merge;
                for(let row = merge[0]; row <= merge[2]; row++){
                    for(let column = merge[1]; column <= merge[3]; column++){
                        if(row !== merge[0] || column !== merge[1]) covered.add(`${row},${column}`);
                    }
                }
            }
            const rows = table.createTBody();
            for(let row = 0; row < rowCount; row++){
                const line = rows.insertRow();
                if(sheet.heights[row]) line.style.height = `${sheet.heights[row]}px`;
                appendSheetCell(line, "th", String(row + 1));
                const values = sheet.rows[row] || [];
                for(let column = 0; column < columnCount; column++){
                    if(covered.has(`${row},${column}`)) continue;
                    const raw = values[column] ?? "";
                    const cell = appendSheetCell(line, "td", Array.isArray(raw) ? raw[0] : raw);
                    if(Array.isArray(raw)) cell.style.cssText = sheet.styles[raw[1]];
                    const merge = anchors[`${row},${column}`];
                    if(merge){
                        cell.rowSpan = merge[2] - merge[0] + 1;
                        cell.colSpan = merge[3] - merge[1] + 1;
                    }
                    cell.dataset.row = row;
                    cell.dataset.col = column;
                }
            }
            table.addEventListener("click", event => {
                const cell = event.target.closest("td");
                if(cell) select(table, cell);
            });
            body.replaceChildren();
            if(sheet.truncated){
                const note = repoPlaceholder("sheet_truncated");
                note.className = "graph-note";
                body.appendChild(note);
            }
            body.appendChild(table);
            body.scrollTop = 0;
            body.scrollLeft = 0;
            select(table, rows.rows[0].cells[1]);
        };
        file.sheets.forEach((sheet, index) => {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = sheet.name;
            button.addEventListener("click", () => showSheet(index));
            tabs.appendChild(button);
        });
        wrapper.append(bar, body, tabs);
        container.appendChild(wrapper);
        showSheet(0);
    }

    function escapeHtml(text){
        return text.replace(/[&<>"']/g, char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[char]);
    }

    function resolveRepoPath(basePath, target){
        const parts = basePath.split("/").slice(0, -1);
        for(const part of decodeURI(target).split("/")){
            if(part === "..") parts.pop();
            else if(part && part !== ".") parts.push(part);
        }
        return parts.join("/");
    }

    function markdownLink(label, href, basePath){
        const url = href.replace(/&amp;/g, "&");
        if(/^(https?:|mailto:)/i.test(url)) return `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`;
        if(url.startsWith("#")) return `<a>${label}</a>`;
        const path = resolveRepoPath(basePath, url.split("#")[0]);
        if(REPO_DATA.files.some(file => file.path === path)) return `<a href="#" data-repo-path="${escapeHtml(path)}">${label}</a>`;
        return `<a title="${href}">${label}</a>`;
    }

    function markdownImage(alt, src, basePath){
        const url = src.replace(/&amp;/g, "&");
        if(/^https?:/i.test(url)) return `<img src="${src}" alt="${alt}">`;
        const file = REPO_DATA.files.find(item => item.path === resolveRepoPath(basePath, url) && item.media && item.media.startsWith("image/"));
        return file ? `<img src="data:${file.media};base64,${file.data}" alt="${alt}">` : alt;
    }

    function markdownInline(text, basePath){
        const stash = [];
        const keep = html => `\u0000${stash.push(html) - 1}\u0000`;
        let html = escapeHtml(text)
            .replace(/`([^`]+)`/g, (_, code) => keep(`<code>${code}</code>`))
            .replace(/!\[([^\]]*)\]\(\s*([^)\s]+)(?:\s+&quot;.*?&quot;)?\s*\)/g, (_, alt, src) => keep(markdownImage(alt, src, basePath)))
            .replace(/\[([^\]]+)\]\(\s*([^)\s]+)(?:\s+&quot;.*?&quot;)?\s*\)/g, (_, label, href) => keep(markdownLink(label, href, basePath)))
            .replace(/&lt;(https?:\/\/[^\s&]+)&gt;|(^|[\s(])(https?:\/\/[^\s<)]+)/g, (match, bracketed, prefix, bare) => {
                const url = bracketed || bare;
                return (prefix || "") + keep(`<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`);
            })
            .replace(/\*\*(\S(?:.*?\S)?)\*\*/g, "<strong>$1</strong>")
            .replace(/__(\S(?:.*?\S)?)__/g, "<strong>$1</strong>")
            .replace(/\*(\S(?:.*?\S)?)\*/g, "<em>$1</em>")
            .replace(/(^|\W)_(\S(?:.*?\S)?)_(?=\W|$)/g, "$1<em>$2</em>")
            .replace(/~~(\S(?:.*?\S)?)~~/g, "<del>$1</del>");
        for(let pass = 0; pass < 3 && html.includes("\u0000"); pass++) html = html.replace(/\u0000(\d+)\u0000/g, (_, index) => stash[index]);
        return html;
    }

    const MD_LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
    const MD_TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

    function markdownBlockStart(lines, index){
        const line = lines[index];
        return /^\s*(#{1,6}\s|```|~~~|>)/.test(line) || MD_LIST.test(line) || /^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)
            || (line.includes("|") && index + 1 < lines.length && MD_TABLE_RULE.test(lines[index + 1]));
    }

    function markdownList(block, basePath){
        const indent = block[0].match(/^\s*/)[0].length;
        const ordered = /^\s*\d/.test(block[0]);
        const items = [];
        for(const line of block){
            const match = line.match(MD_LIST);
            if(match && match[1].length <= indent) items.push([match[3]]);
            else if(items.length) items[items.length - 1].push(line);
        }
        const html = items.map(([first, ...rest]) => {
            const task = first.match(/^\[([ xX])\]\s+(.*)$/);
            let body = task ? `<input type="checkbox" disabled${task[1] === " " ? "" : " checked"}>${markdownInline(task[2], basePath)}` : markdownInline(first, basePath);
            const nested = rest.filter(line => line.trim());
            if(nested.length){
                const shift = Math.min(...nested.map(line => line.match(/^\s*/)[0].length));
                const inner = nested.map(line => line.slice(shift));
                body += MD_LIST.test(inner[0]) ? renderMarkdown(inner.join("\n"), basePath) : ` ${markdownInline(inner.join(" "), basePath)}`;
            }
            return `<li>${body}</li>`;
        }).join("");
        return ordered ? `<ol>${html}</ol>` : `<ul>${html}</ul>`;
    }

    function renderMarkdown(text, basePath){
        const lines = text.replace(/\r\n?/g, "\n").split("\n");
        const out = [];
        let index = 0;
        while(index < lines.length){
            const line = lines[index];
            let match;
            if(!line.trim()){
                index++;
            } else if((match = line.match(/^\s*(```|~~~)/))){
                const code = [];
                index++;
                while(index < lines.length && !lines[index].trim().startsWith(match[1])) code.push(lines[index++]);
                index++;
                out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
            } else if((match = line.match(/^\s*(#{1,6})\s+(.*?)\s*#*\s*$/))){
                out.push(`<h${match[1].length}>${markdownInline(match[2], basePath)}</h${match[1].length}>`);
                index++;
            } else if(/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)){
                out.push("<hr>");
                index++;
            } else if(/^\s*>/.test(line)){
                const quote = [];
                while(index < lines.length && /^\s*>/.test(lines[index])) quote.push(lines[index++].replace(/^\s*>\s?/, ""));
                out.push(`<blockquote>${renderMarkdown(quote.join("\n"), basePath)}</blockquote>`);
            } else if(line.includes("|") && index + 1 < lines.length && MD_TABLE_RULE.test(lines[index + 1])){
                const cells = row => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
                const aligns = cells(lines[index + 1]).map(cell => cell.startsWith(":") && cell.endsWith(":") ? "center" : cell.endsWith(":") ? "right" : "");
                const cell = (tag, value, column) => `<${tag}${aligns[column] ? ` style="text-align:${aligns[column]}"` : ""}>${markdownInline(value, basePath)}</${tag}>`;
                const head = cells(line).map((value, column) => cell("th", value, column)).join("");
                const body = [];
                index += 2;
                while(index < lines.length && lines[index].includes("|") && lines[index].trim()){
                    body.push(`<tr>${cells(lines[index++]).map((value, column) => cell("td", value, column)).join("")}</tr>`);
                }
                out.push(`<table><thead><tr>${head}</tr></thead><tbody>${body.join("")}</tbody></table>`);
            } else if(MD_LIST.test(line)){
                const block = [];
                while(index < lines.length){
                    const current = lines[index];
                    if(!current.trim()){
                        if(index + 1 < lines.length && (/^\s+\S/.test(lines[index + 1]) || MD_LIST.test(lines[index + 1]))){
                            index++;
                            continue;
                        }
                        break;
                    }
                    if(block.length && !/^\s/.test(current) && !MD_LIST.test(current)) break;
                    block.push(current);
                    index++;
                }
                out.push(markdownList(block, basePath));
            } else {
                const paragraph = [];
                while(index < lines.length && lines[index].trim() && (!paragraph.length || !markdownBlockStart(lines, index))){
                    paragraph.push(lines[index++]);
                }
                out.push(`<p>${paragraph.map(item => markdownInline(item.trim(), basePath) + (/(\s{2}|\\)$/.test(item) ? "<br>" : "")).join(" ")}</p>`);
            }
        }
        return out.join("\n");
    }

    function renderRepoPreview(file){
        const container = document.getElementById("repo-preview");
        if(file.office){
            const article = document.createElement("article");
            article.className = "md-body";
            const text = document.createElement("pre");
            text.textContent = file.content;
            article.appendChild(text);
            container.replaceChildren(article);
            return;
        }
        if(file.sheets){
            renderRepoSheets(file, container);
            return;
        }
        if(/\.html?$/i.test(file.path)){
            const hash = repoState.pendingHash || "";
            repoState.pendingHash = "";
            // Relative links cannot resolve inside srcdoc, so they are relayed to the report to open the repo file.
            const bridge = `<script>(() => {
                const hash = ${JSON.stringify(hash)};
                if(hash && !location.hash) location.hash = hash;
                document.addEventListener("click", event => {
                    const link = event.target.closest && event.target.closest("a[href]");
                    const href = link && link.getAttribute("href");
                    if(!href || href.startsWith("#") || /^[a-z][a-z0-9+.-]*:/i.test(href)) return;
                    event.preventDefault();
                    parent.postMessage({rfRepoLink: href}, "*");
                }, true);
            })();<\/script>`;
            const frame = document.createElement("iframe");
            frame.className = "repo-html-frame";
            // Scripts run in an opaque origin: they cannot reach the report or its data.
            frame.setAttribute("sandbox", "allow-scripts allow-popups allow-popups-to-escape-sandbox");
            frame.title = file.path;
            const html = /<head[^>]*>/i.test(file.content)
                ? file.content.replace(/<head[^>]*>/i, head => head + bridge)
                : bridge + file.content;
            const robotArtifact = /(?:^|\/)(?:log|report)\.html$/i.test(file.path)
                && /<meta\b(?=[^>]*\bname=["']generator["'])(?=[^>]*\bcontent=["']Robot Framework\b)[^>]*>/i.test(file.content);
            if(REPO_DATA.robot_preview_url && robotArtifact){
                frame.setAttribute("sandbox", "allow-scripts");
                frame.addEventListener("load", () => {
                    if(frame.isConnected) frame.contentWindow.postMessage({rfRobotPreview: html}, "*");
                }, {once: true});
                frame.src = REPO_DATA.robot_preview_url;
            } else {
                frame.srcdoc = html;
            }
            container.appendChild(frame);
            return;
        }
        const article = document.createElement("article");
        article.className = "md-body";
        article.innerHTML = renderMarkdown(file.content, file.path);
        article.addEventListener("click", event => {
            const link = event.target.closest("a[data-repo-path]");
            if(!link) return;
            event.preventDefault();
            pushRepoHistory();
            openRepoFile(link.dataset.repoPath);
        });
        container.appendChild(article);
        container.scrollTop = 0;
    }

    function revealDefinition(label, prefix){
        const wanted = normalizeRobotName(label);
        for(const row of document.querySelectorAll("#repo-code .code-line")){
            const text = row.querySelector(".lc").textContent;
            const name = text && !/^\s/.test(text) ? normalizeRobotName(text) : "";
            if(name && (name === wanted || (prefix && (name.startsWith(`${wanted} `) || name.startsWith(`${wanted}=`))))){
                setRepoView("code");
                row.scrollIntoView({block: "center"});
                row.classList.add("flash");
                setTimeout(() => row.classList.remove("flash"), 1600);
                return;
            }
        }
    }

    function svgElement(name, attributes){
        const element = document.createElementNS(SVG_NS, name);
        for(const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
        return element;
    }

    function graphColumns(graph){
        const maxLevel = Math.max(...graph.nodes.map(node => node.level));
        const columns = Array.from({length: maxLevel + 1}, () => []);
        for(const node of graph.nodes) columns[node.level].push(node);
        const parents = {};
        for(const edge of graph.edges){
            if(!parents[edge.to]) parents[edge.to] = [];
            parents[edge.to].push(edge.from);
        }
        const rowIndex = {};
        columns.forEach((column, level) => {
            if(level > 0){
                // Order each column by its parents' average row to limit edge crossings.
                const weight = node => {
                    const rows = (parents[node.id] || []).map(id => rowIndex[id]).filter(row => row !== undefined);
                    return rows.length ? rows.reduce((sum, row) => sum + row, 0) / rows.length : 1e9;
                };
                column.sort((a, b) => weight(a) - weight(b));
            }
            column.forEach((node, index) => { rowIndex[node.id] = index; });
        });
        return columns;
    }

    function renderRepoGraph(graph){
        const canvas = document.getElementById("graph-canvas");
        canvas.replaceChildren();
        const dims = Object.assign({}, GRAPH, graph.layout || {});
        const architecture = graph.mode === "architecture";
        document.getElementById("graph-note").hidden = !graph.truncated;
        const kinds = new Set(graph.nodes.map(node => node.kind));
        for(const item of document.querySelectorAll(".graph-legend .legend-item")) item.hidden = !kinds.has(item.dataset.kind);
        if(!graph.nodes.length){
            canvas.appendChild(repoPlaceholder("graph_empty"));
            return;
        }
        const columns = graphColumns(graph).filter(column => column.length);
        const step = dims.nodeHeight + dims.rowGap;
        const maxRows = Math.max(...columns.map(column => column.length));
        const width = dims.padding * 2 + columns.length * dims.nodeWidth + (columns.length - 1) * dims.columnGap;
        const height = dims.padding * 2 + maxRows * step - dims.rowGap;
        const position = {};
        columns.forEach((column, level) => {
            const offset = (maxRows - column.length) * step / 2;
            column.forEach((node, index) => {
                position[node.id] = {x: dims.padding + level * (dims.nodeWidth + dims.columnGap), y: dims.padding + offset + index * step};
            });
        });

        const sizer = document.createElement("div");
        sizer.className = "graph-sizer";
        const stage = document.createElement("div");
        stage.className = "graph-stage";
        stage.style.width = `${width}px`;
        stage.style.height = `${height}px`;
        const svg = svgElement("svg", {width, height});
        const defs = svgElement("defs", {});
        for(const [id, color] of [["graph-arrow", "#94a3b8"], ["graph-arrow-active", "#3b82f6"]]){
            const marker = svgElement("marker", {id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse"});
            marker.appendChild(svgElement("path", {d: "M0,0 L10,5 L0,10 z", fill: color}));
            defs.appendChild(marker);
        }
        svg.appendChild(defs);

        const edgeItems = [];
        for(const edge of graph.edges){
            const from = position[edge.from];
            const to = position[edge.to];
            if(!from || !to) continue;
            const y1 = from.y + dims.nodeHeight / 2;
            const y2 = to.y + dims.nodeHeight / 2;
            const x1 = from.x + dims.nodeWidth;
            let d;
            let labelX;
            if(to.x > from.x){
                const x2 = to.x - 4;
                const bend = (x2 - x1) / 2;
                d = `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`;
                labelX = (x1 + x2) / 2;
            } else {
                const x2 = to.x + dims.nodeWidth + 4;
                d = `M${x1},${y1} C${x1 + 60},${y1} ${x2 + 60},${y2} ${x2},${y2}`;
                labelX = Math.max(x1, x2) + 46;
            }
            const path = svgElement("path", {d, class: `graph-edge${edge.flag ? ` edge-${edge.flag}` : ""}`, "marker-end": "url(#graph-arrow)"});
            if(edge.flag){
                const tooltip = svgElement("title", {});
                tooltip.textContent = repoText(`flag_${edge.flag}`);
                path.appendChild(tooltip);
            }
            svg.appendChild(path);
            let label = null;
            if(edge.count > 1){
                label = svgElement("text", {x: labelX, y: (y1 + y2) / 2 - 4, class: "graph-edge-label", "text-anchor": "middle"});
                label.textContent = `\u00d7${edge.count}`;
                svg.appendChild(label);
            }
            edgeItems.push({edge, path, label});
        }
        stage.appendChild(svg);

        const nodeElements = {};
        let pinned = null;
        for(const node of graph.nodes){
            const element = document.createElement("div");
            element.className = `graph-node gk-${node.kind}${node.defined || node.path ? " defined" : ""}${architecture ? " arch-node" : ""}`;
            element.style.left = `${position[node.id].x}px`;
            element.style.top = `${position[node.id].y}px`;
            element.style.width = `${dims.nodeWidth}px`;
            element.style.height = `${dims.nodeHeight}px`;
            element.title = node.title || node.label;
            const label = document.createElement("span");
            label.className = "node-label";
            label.textContent = node.label;
            element.appendChild(label);
            if(architecture){
                appendArchitectureMeta(element, node);
            }
            element.addEventListener("mouseenter", () => { if(!pinned) focusGraphNode(stage, node.id, edgeItems, nodeElements); });
            element.addEventListener("mouseleave", () => { if(!pinned) clearGraphFocus(stage, edgeItems); });
            element.addEventListener("click", () => {
                clearGraphFocus(stage, edgeItems);
                if(pinned) nodeElements[pinned].classList.remove("pinned");
                pinned = pinned === node.id ? null : node.id;
                if(pinned){
                    element.classList.add("pinned");
                    focusGraphNode(stage, node.id, edgeItems, nodeElements, true);
                }
            });
            if(node.path) element.addEventListener("dblclick", () => {
                pushRepoHistory();
                openRepoFile(node.path);
                if(node.reveal) revealDefinition(node.reveal);
            });
            else if(node.defined) element.addEventListener("dblclick", () => {
                pushRepoHistory();
                revealDefinition(node.label, node.kind === "variable");
            });
            nodeElements[node.id] = element;
            stage.appendChild(element);
        }
        sizer.appendChild(stage);
        canvas.appendChild(sizer);
        canvas.scrollLeft = 0;
        canvas.scrollTop = 0;
        applyGraphZoom();
    }

    function focusGraphNode(stage, nodeId, edgeItems, nodeElements, transitive){
        stage.classList.add("focus");
        nodeElements[nodeId].classList.add("active");
        const related = new Set([nodeId]);
        if(transitive){
            for(const [source, target] of [["from", "to"], ["to", "from"]]){
                const pending = [nodeId];
                const seen = new Set(pending);
                while(pending.length){
                    const current = pending.pop();
                    for(const item of edgeItems){
                        if(item.edge[source] !== current || seen.has(item.edge[target])) continue;
                        seen.add(item.edge[target]);
                        related.add(item.edge[target]);
                        pending.push(item.edge[target]);
                    }
                }
            }
        }
        for(const item of edgeItems){
            const linked = transitive
                ? related.has(item.edge.from) && related.has(item.edge.to)
                : item.edge.from === nodeId || item.edge.to === nodeId;
            if(!linked) continue;
            item.path.classList.add("active");
            item.path.setAttribute("marker-end", "url(#graph-arrow-active)");
            if(item.label) item.label.classList.add("active");
            for(const end of [item.edge.from, item.edge.to]) if(nodeElements[end]) nodeElements[end].classList.add("active");
        }
    }

    function appendArchitectureMeta(element, node){
        const meta = document.createElement("div");
        meta.className = "node-meta";
        const parts = [];
        if(node.tests !== undefined) parts.push(`${node.tests} ${repoText("c_tests")}`);
        if(node.keywords !== undefined) parts.push(`${node.keywords} ${repoText("c_keywords")}`);
        if(node.importers && node.importers.length){
            parts.push(`\u2191${node.importers.length}`);
            element.title += "\n" + repoText("setting_usage_tooltip")
                .replace("{count}", node.importers.length).replace("{files}", node.importers.join(", "));
        }
        if(parts.length){
            const text = document.createElement("span");
            text.textContent = parts.join(" \u00b7 ");
            meta.appendChild(text);
        }
        for(const flag of node.flags || []){
            const badge = document.createElement("span");
            badge.className = `node-flag flag-${flag}`;
            badge.textContent = repoText(`flag_${flag}`);
            meta.appendChild(badge);
        }
        if(meta.childElementCount) element.appendChild(meta);
    }

    const ARCHITECTURE = "::architecture";

    function architectureGraph(){
        const graph = REPO_DATA.architecture;
        if(document.getElementById("arch-libraries").checked) return graph;
        const nodes = graph.nodes.filter(node => node.kind !== "library");
        const kept = new Set(nodes.map(node => node.id));
        return {...graph, nodes, edges: graph.edges.filter(edge => kept.has(edge.from) && kept.has(edge.to))};
    }

    function openArchitecture(){
        repoState.path = ARCHITECTURE;
        repoState.viewKey = "archView";
        for(const button of document.querySelectorAll("#repo-tree .repo-file")) button.classList.remove("active");
        document.getElementById("repo-arch-button").classList.add("active");
        document.getElementById("repo-file-path").textContent = repoText("repo_architecture");
        document.getElementById("repo-view-switch").hidden = true;
        document.getElementById("arch-alerts").hidden = false;
        const summary = REPO_DATA.architecture.summary;
        for(const flag of ["orphan", "cycle", "unused"]){
            const chip = document.getElementById(`arch-${flag}`);
            chip.hidden = !summary[flag];
            chip.querySelector("b").textContent = summary[flag];
        }
        renderRepoGraph(architectureGraph());
        applyRepoView("graph");
    }

    function clearGraphFocus(stage, edgeItems){
        stage.classList.remove("focus");
        for(const element of stage.querySelectorAll(".active")) element.classList.remove("active");
        for(const item of edgeItems) item.path.setAttribute("marker-end", "url(#graph-arrow)");
    }

    function applyGraphZoom(){
        const stage = document.querySelector("#graph-canvas .graph-stage");
        const sizer = document.querySelector("#graph-canvas .graph-sizer");
        document.getElementById("graph-zoom-value").textContent = `${Math.round(repoState.zoom * 100)}%`;
        if(!stage) return;
        stage.style.transform = `scale(${repoState.zoom})`;
        sizer.style.width = `${parseFloat(stage.style.width) * repoState.zoom}px`;
        sizer.style.height = `${parseFloat(stage.style.height) * repoState.zoom}px`;
    }

    function zoomGraph(delta){
        repoState.zoom = delta ? Math.min(2, Math.max(0.3, Math.round((repoState.zoom + delta) * 10) / 10)) : 1;
        applyGraphZoom();
    }

    (() => {
        const canvas = document.getElementById("graph-canvas");
        let drag = null;
        canvas.addEventListener("wheel", event => {
            if(!event.ctrlKey) return;
            event.preventDefault();
            zoomGraph(event.deltaY < 0 ? 0.1 : -0.1);
        }, {passive: false});
        canvas.addEventListener("mousedown", event => {
            if(event.button !== 0 || event.target.closest(".graph-node")) return;
            drag = {x: event.clientX, y: event.clientY, left: canvas.scrollLeft, top: canvas.scrollTop};
            canvas.classList.add("dragging");
        });
        window.addEventListener("mousemove", event => {
            if(!drag) return;
            canvas.scrollLeft = drag.left - (event.clientX - drag.x);
            canvas.scrollTop = drag.top - (event.clientY - drag.y);
        });
        window.addEventListener("mouseup", () => {
            drag = null;
            canvas.classList.remove("dragging");
        });
    })();
    </script>
"""


def _repository_panel(repo_data):
    # Escaping "<" keeps file contents such as "</script>" from closing the data block.
    data_json = (
        json.dumps(repo_data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    truncated = f"<div class='graph-note'>{_t('repo_truncated')}</div>" if repo_data["truncated"] else ""
    legend = "".join(
        f"<span class='legend-item gk-{kind}' data-kind='{kind}'>{_t(f'legend_{kind}')}</span>"
        for kind in ("suite", "test", "user", "technical", "unresolved", "file", "resource", "library", "variables", "variable")
    )
    filter_placeholder = escape(TRANSLATIONS[DEFAULT_LANGUAGE]["repo_filter"], quote=True)
    return f"""
    <div id="tab-repo" class="tab-panel" hidden>
    <div class="repo-layout">
    <aside class="repo-sidebar">
    <div class="repo-root" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
        <span>{escape(repo_data['root'])}</span>
        <button type="button" class="theme-toggle" id="repo-vscode" hidden
                title="Open project in VS Code" aria-label="Open project in VS Code">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m17 3 4 2v14l-4 2-9-8-4 4-2-2 5-4-5-4 2-2 4 4 9-6Zm0 4-6 5 6 5Z"/></svg>
        </button>
    </div>
    <script>
    (() => {{
        if (window.parent === window) return;
        const button = document.getElementById('repo-vscode');
        window.addEventListener('message', event => {{
            if (event.source === window.parent && event.data?.type === 'rf-vscode-available') button.hidden = false;
        }});
        button.addEventListener('click', () => window.parent.postMessage({{type:'rf-vscode-open'}}, '*'));
    }})();
    </script>
    <button type="button" id="repo-arch-button" class="repo-arch-button" onclick="pushRepoHistory(); openArchitecture()">&#9671; {_t('repo_architecture')}</button>
    <input class="repo-filter" type="search" placeholder="{filter_placeholder}" data-i18n-placeholder="repo_filter" oninput="filterRepoTree(this.value)">
    <div id="repo-tree" class="repo-tree"></div>
    {truncated}
    </aside>
    <section class="repo-viewer">
    <div class="repo-viewer-header">
    <div class="repo-viewer-title">
    <button type="button" id="repo-back" class="repo-back" hidden onclick="goBackRepo()" title="Alt+←">&larr; {_t('repo_back')}</button>
    <div id="repo-file-path" class="repo-file-path"></div>
    </div>
    <div id="repo-view-switch" class="repo-view-switch" hidden>
    <button type="button" data-view="preview" onclick="setRepoView('preview')">{_t('view_preview')}</button>
    <button type="button" data-view="code" class="active" onclick="setRepoView('code')">{_t('view_code')}</button>
    <button type="button" data-view="graph" onclick="setRepoView('graph')">{_t('view_graph')}</button>
    </div>
    </div>
    <div id="repo-code" class="repo-code"><div class="repo-placeholder">{_t('repo_select_file')}</div></div>
    <div id="repo-preview" class="repo-preview" hidden></div>
    <div id="repo-graph" class="repo-graph" hidden>
    <div class="graph-toolbar">
    <div class="graph-legend">{legend}</div>
    <span class="arch-hint">{_t('arch_hint')}</span>
    <div class="graph-zoom">
    <button type="button" onclick="zoomGraph(-0.1)" aria-label="Zoom out">&minus;</button>
    <span id="graph-zoom-value">100%</span>
    <button type="button" onclick="zoomGraph(0.1)" aria-label="Zoom in">+</button>
    <button type="button" onclick="zoomGraph(0)" aria-label="Reset zoom">1:1</button>
    </div>
    </div>
    <div id="arch-alerts" class="arch-alerts" hidden>
    <label><input type="checkbox" id="arch-libraries" checked onchange="openArchitecture()"> {_t('arch_show_libraries')}</label>
    <span id="arch-orphan" class="arch-chip flag-orphan"><b></b> {_t('flag_orphan')}</span>
    <span id="arch-cycle" class="arch-chip flag-cycle"><b></b> {_t('flag_cycle')}</span>
    <span id="arch-unused" class="arch-chip flag-unused"><b></b> {_t('flag_unused')}</span>
    </div>
    <div id="graph-note" class="graph-note" hidden>{_t('graph_truncated')}</div>
    <div id="graph-canvas" class="graph-canvas"></div>
    </div>
    </section>
    </div>
    </div>
    <script type="application/json" id="repo-data">{data_json}</script>
        {_REPO_SCRIPT}
        """


def _analysis_location_button(path, line, label, open_label):
    if not path:
        return escape(str(label))
    attributes = (
        f" data-analysis-path='{escape(str(path), quote=True)}'"
        + (f" data-analysis-line='{int(line)}'" if line else "")
    )
    return (
        f"<button type='button' class='analysis-location'{attributes} "
        f"aria-label='{escape(open_label, quote=True)}' title='{escape(str(label), quote=True)}'>"
        f"<span>{escape(str(label))}</span><svg viewBox='0 0 24 24' aria-hidden='true'>"
        "<path d='M14 3h7v7M10 14 21 3M19 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h6'/></svg></button>"
    )


def _analysis_panel(analysis, language):
        labels = _analysis_copy(language)
        status = analysis.get("status", "unavailable")
        status_label = {
                "complete": labels["robocop_ok"],
                "disabled": labels["robocop_disabled"],
                "unavailable": labels["robocop_unavailable"],
                "error": labels["robocop_error"],
        }.get(status, labels["robocop_error"])
        version = analysis.get("version")
        status_detail = f"Robocop {escape(str(version))}" if version else escape(analysis.get("message", ""))

        metrics = "".join(
            f"<button type='button' class='analysis-kpi {escape(str(item.get('tone', 'neutral')))}' "
            f"data-analysis-action='{escape(str(item.get('action', 'findings')), quote=True)}' "
            f"data-analysis-severity='{escape(str(item.get('severity', '')), quote=True)}' "
            f"title='{escape(str(item.get('help', item.get('label', ''))), quote=True)}' "
            f"aria-label='{escape(str(item.get('label', '')) + ': ' + str(item.get('value', '—')) + '. ' + str(item.get('help', '')), quote=True)}' "
            f"onclick='activateAnalysisKpi(this)'>"
                f"<div class='analysis-kpi-label'>{escape(str(item.get('label', '')))}</div>"
            f"<div class='analysis-kpi-value'>{escape(str(item.get('value', '—')))}</div></button>"
                for item in analysis.get("metrics", [])
        )

        phases = []
        for phase in analysis.get("phases", []):
                recommendations = []
                for item in phase.get("items", []):
                        priority = str(item.get("priority", "Review"))
                        priority_class = "high" if priority.casefold() in ("high", "élevée") else "medium" if priority.casefold() in ("medium", "moyenne") else "review"
                        detail_groups = []
                        for detail in item.get("details", []):
                            locations = detail.get("locations") or ([detail] if detail.get("path") else [])
                            if not locations:
                                continue
                            links = "".join(
                                _analysis_location_button(location.get("path"), location.get("line"), location.get("label", location.get("path", "")), labels["open"])
                                for location in locations
                            )
                            detail_groups.append(
                                f"<div class='analysis-detail-group'><strong>{escape(str(detail.get('label', '')))}</strong>"
                                f"<div class='analysis-detail-paths'>{links}</div></div>"
                            )
                        detail_count = sum(
                            len(detail.get("locations", [])) or int(bool(detail.get("path")))
                            for detail in item.get("details", [])
                        )
                        details_html = (
                            f"<details class='analysis-details'><summary>{escape(labels['show_details'])} ({detail_count})</summary>"
                            f"<div class='analysis-detail-list'>{''.join(detail_groups)}</div></details>"
                            if detail_groups else ""
                        )
                        recommendations.append(
                            f"<div class='analysis-rec' id='analysis-rec-{escape(str(item.get('anchor', '')))}'>"
                            f"<div><div class='analysis-rec-title'>{escape(str(item.get('title', '')))}</div>"
                                f"<span class='analysis-priority {priority_class}'>{escape(priority)}</span></div>"
                                f"<div><strong>{escape(labels['evidence'])}</strong><p>{escape(str(item.get('evidence', '')))}</p>{details_html}</div>"
                                f"<div class='analysis-rec-action'><strong>{escape(labels['action'])}</strong><p>{escape(str(item.get('action', ''))).replace(chr(10), '<br>')}</p>"
                                f"<span class='analysis-source'>{escape(str(item.get('source', '')))}</span></div></div>"
                        )
                phases.append(
                        f"<section class='analysis-phase'><h4>{escape(str(phase.get('title', '')))}</h4>"
                        f"{''.join(recommendations)}</section>"
                )

        severity_counts = analysis.get("severity_counts", {})
        rule_summary = "".join(
            f"<button type='button' class='analysis-filter-chip analysis-severity {escape(str(item.get('severity', 'I')))}' "
            f"data-analysis-severity='{escape(str(item.get('severity', 'I')), quote=True)}' "
            f"data-analysis-query='{escape(str(item.get('rule_id', '')), quote=True)}' "
            f"title='{escape(labels['filter_rule'], quote=True)}' onclick='filterAnalysisFromChip(this)'>"
            f"{escape(str(item.get('rule_id', '')))} · {escape(str(item.get('count', 0)))}</button>"
            for item in analysis.get("rule_summary", [])[:12]
        )
        findings = []
        for item in analysis.get("findings", []):
                severity = str(item.get("severity", "I"))
                search_text = " ".join(str(item.get(key, "")) for key in ("rule_id", "rule_name", "description", "file")).casefold()
                location = str(item.get("file", ""))
                line = item.get("line")
                if line:
                        location += f":{line}"
                        if item.get("column"):
                                location += f":{item['column']}"
                findings.append(
                        f"<tr data-severity='{escape(severity, quote=True)}' data-search='{escape(search_text, quote=True)}'>"
                        f"<td><span class='analysis-severity {escape(severity)}'>{escape(severity)}</span></td>"
                    f"<td class='analysis-rule-id'>{escape(str(item.get('rule_id', '')))}</td>"
                    f"<td class='analysis-rule-name'>{escape(str(item.get('rule_name', '')))}</td>"
                    f"<td class='analysis-file'>{_analysis_location_button(item.get('file'), line, location, labels['open']) if item.get('file') else ''}</td>"
                        f"<td>{escape(str(item.get('description', '')))}</td></tr>"
                )
        if not findings:
                findings_html = f"<tr><td colspan='5' class='analysis-empty'>{escape(labels['no_findings'])}</td></tr>"
        else:
                findings_html = "".join(findings)
        unavailable_note = ""
        if status != "complete":
                note = labels["install"] if status == "unavailable" else analysis.get("message", "")
                unavailable_note = f"<p class='analysis-footnote'>{escape(str(note))}</p>"

        return f"""
        <div id="tab-analysis" class="tab-panel" hidden>
            <div class="analysis-panel">
                <header class="analysis-heading">
                    <h2>{escape(labels['title'])}</h2>
                    <p>{escape(labels['subtitle'])}</p>
                    <span class="analysis-status {escape(status)}">{escape(status_label)}{f' · {status_detail}' if status_detail else ''}</span>
                    {unavailable_note}
                </header>
                <section class="analysis-block">
                    <h3>{escape(labels['overview'])}</h3>
                    <div class="analysis-kpis">{metrics}</div>
                </section>
                <section class="analysis-block">
                    <h3>{escape(labels['recommendations'])}</h3>
                    {''.join(phases)}
                    <p id="analysis-findings-intro" class="analysis-footnote">{escape(labels['manual_note'])}</p>
                </section>
                <section class="analysis-block">
                    <h3>{escape(labels['findings'])}</h3>
                    <div class="analysis-robo-summary">
                        <button type="button" class="analysis-filter-chip analysis-severity E" data-analysis-severity="E" title="{escape(labels['errors'], quote=True)}" onclick="filterAnalysisFromChip(this)">{escape(labels['errors'])}: {severity_counts.get('E', 0)}</button>
                        <button type="button" class="analysis-filter-chip analysis-severity W" data-analysis-severity="W" title="{escape(labels['warnings'], quote=True)}" onclick="filterAnalysisFromChip(this)">{escape(labels['warnings'])}: {severity_counts.get('W', 0)}</button>
                        <button type="button" class="analysis-filter-chip analysis-severity I" data-analysis-severity="I" title="{escape(labels['info'], quote=True)}" onclick="filterAnalysisFromChip(this)">{escape(labels['info'])}: {severity_counts.get('I', 0)}</button>
                        {rule_summary}
                    </div>
                    <div class="analysis-findings-tools">
                        <input id="analysis-search" type="search" placeholder="{escape(labels['search'], quote=True)}" oninput="filterAnalysisFindings()">
                        <select id="analysis-severity" onchange="filterAnalysisFindings()">
                            <option value="">{escape(labels['all'])}</option>
                            <option value="E">{escape(labels['errors'])}</option>
                            <option value="W">{escape(labels['warnings'])}</option>
                            <option value="I">{escape(labels['info'])}</option>
                        </select>
                        <span id="analysis-findings-count" class="analysis-findings-count">{len(findings)} / {len(findings)}</span>
                    </div>
                    <div class="analysis-table-wrap"><table id="analysis-findings" class="analysis-table">
                        <thead><tr><th>{escape(labels['severity'])}</th><th>{escape(labels['rule_id'])}</th><th>{escape(labels['rule_name'])}</th><th>{escape(labels['location'])}</th><th>{escape(labels['finding'])}</th></tr></thead>
                        <tbody>{findings_html}</tbody>
                    </table></div>
                </section>
            </div>
        </div>
        """


_SCRIPT = """
    <script>
    const I18N = __I18N__;

    function toggle(id){
        let el = document.getElementById(id);
        el.style.display = el.style.display === "block" ? "none" : "block";
    }

    function setAllSections(expanded){
        for(let content of document.getElementsByClassName("content")){
            content.style.display = expanded ? "block" : "none";
        }
    }

    function updateClearButton(){
        let hasText = document.getElementById("search").value.length > 0;
        document.getElementById("search-clear").style.visibility = hasText ? "visible" : "hidden";
    }

    function runSearch(){
        let q = document.getElementById("search").value.trim().toLowerCase();
        updateClearButton();
        for(let box of document.getElementsByClassName("box")){
            // textContent also covers collapsed content, unlike innerText.
            let match = !q || box.textContent.toLowerCase().includes(q);
            box.style.display = match ? "" : "none";
            let content = box.querySelector(".content");
            if(content) content.style.display = q && match ? "block" : "none";
        }
        for(let section of document.querySelectorAll(".section")){
            let visible = [...section.querySelectorAll(".box")].some(box => box.style.display !== "none");
            section.style.display = visible ? "" : "none";
        }
    }

    function clearSearch(){
        let input = document.getElementById("search");
        input.value = "";
        runSearch();
        input.focus();
    }

    function goTo(sectionId, contentId){
        if(document.getElementById("search").value) clearSearch();
        let section = document.getElementById(sectionId);
        if(!section) return;
        let content = contentId ? document.getElementById(contentId) : null;
        if(content) content.style.display = "block";
        section.scrollIntoView({behavior: "smooth", block: "start"});
    }

    function setLanguage(lang){
        let texts = I18N[lang] || I18N["en"];
        document.documentElement.lang = lang;
        for(let el of document.querySelectorAll("[data-i18n]")){
            let text = texts[el.dataset.i18n];
            if(text !== undefined) el.textContent = text;
        }
        for(let el of document.querySelectorAll("[data-i18n-placeholder]")){
            el.placeholder = texts[el.dataset.i18nPlaceholder];
        }
        for(let el of document.querySelectorAll("[data-i18n-title]")){
            el.title = texts[el.dataset.i18nTitle];
        }
        for(let el of document.querySelectorAll("[data-i18n-aria-label]")){
            el.setAttribute("aria-label", texts[el.dataset.i18nAriaLabel]);
        }
        for(let el of document.querySelectorAll("[data-i18n-usage-count]")){
            let title = texts[el.dataset.i18nUsageCount]
                .replace("{count}", el.dataset.usageCount)
                .replace("{files}", el.dataset.usageFiles);
            el.title = title;
            el.setAttribute("aria-label", title);
                for(let el of document.querySelectorAll("[data-i18n-format]")){
                    let text = texts[el.dataset.i18nFormat];
                    for(let [key, value] of Object.entries(el.dataset)){
                        if(key !== "i18nFormat") text = text.replace(`{${key}}`, value);
                    }
                    el.textContent = text;
                }
        }
        for(let option of document.querySelectorAll(".lang-option")){
            option.classList.toggle("selected", option.dataset.lang === lang);
        }
        document.getElementById("lang-menu").classList.remove("open");
    }

    function toggleLanguageMenu(event){
        event.stopPropagation();
        document.getElementById("lang-menu").classList.toggle("open");
    }

    function toggleKeywordPin(event, button){
        event.stopPropagation();
        let detail = button.closest(".keyword-detail");
        let pinned = detail.classList.toggle("pinned");
        let key = pinned ? "unpin_keyword" : "pin_keyword";
        let text = (I18N[document.documentElement.lang] || I18N["en"])[key];
        button.dataset.i18nTitle = key;
        button.dataset.i18nAriaLabel = key;
        button.innerHTML = pinned ? button.dataset.iconPin : button.dataset.iconUnpin;
        button.title = text;
        button.setAttribute("aria-label", text);
    }

    function positionKeywordCallout(detail){
        if(!detail.open) return;
        let summary = detail.querySelector("summary");
        let callout = detail.querySelector(".keyword-callout");
        let anchor = summary.getBoundingClientRect();
        let panel = callout.getBoundingClientRect();
        let left = Math.max(12, Math.min(anchor.left, window.innerWidth - panel.width - 12));
        let below = window.innerHeight - anchor.bottom - 12;
        let top = below >= panel.height + 8
            ? anchor.bottom + 8
            : Math.max(12, anchor.top - panel.height - 8);
        callout.style.left = `${left}px`;
        callout.style.top = `${top}px`;
    }

    function positionOpenKeywordCallouts(){
        for(let detail of document.querySelectorAll(".keyword-detail[open]")){
            positionKeywordCallout(detail);
        }
    }

    document.addEventListener("click", event => {
        document.getElementById("lang-menu").classList.remove("open");
        let summary = event.target.closest(".keyword-detail > summary");
        if(summary) requestAnimationFrame(() => positionKeywordCallout(summary.parentElement));
        for(let detail of document.querySelectorAll(".keyword-detail[open]")){
            if(!detail.contains(event.target) && !detail.classList.contains("pinned")) detail.open = false;
        }
    });
    window.addEventListener("scroll", positionOpenKeywordCallouts, true);
    window.addEventListener("resize", positionOpenKeywordCallouts);
    document.addEventListener("DOMContentLoaded", () => setLanguage(document.documentElement.lang));
    </script>
"""


def export_html(result, path, scanned_path=None, language=DEFAULT_LANGUAGE, embed_artifacts=False, analysis=None, *, robot_preview_url=None):
    if language not in TRANSLATIONS:
        language = DEFAULT_LANGUAGE
    translations = TRANSLATIONS[language]
    usage_counts, keyword_calls, test_calls, usage_files, definition_files = _keyword_usage_data(result)
    settings_usage = getattr(result, "settings_usage", {})

    if scanned_path is None:
        scanned_path = os.path.dirname(path)

    if os.path.isfile(scanned_path):
        folder_name = os.path.basename(os.path.dirname(scanned_path))
        project_root = os.path.dirname(os.path.abspath(scanned_path))
    else:
        folder_name = os.path.basename(os.path.normpath(scanned_path))
        project_root = os.path.abspath(scanned_path)
    report_dir = os.path.dirname(os.path.abspath(path))
    repo_data = _repository_data(scanned_path, path, result, keyword_calls, test_calls)
    if robot_preview_url:
        repo_data["robot_preview_url"] = robot_preview_url
    robocop = analysis if analysis is not None else collect_robocop(scanned_path)
    analysis_data = build_analysis(result, robocop, repo_data.get("architecture"), project_root, language)

    tests_count = result.summary.get("tests", 0)
    keywords_count = result.summary.get("keywords", 0)
    std_keywords_count = result.summary.get("technical_keywords", 0)
    show_std_tile = getattr(result, "technical_scanned", False)
    tile_columns = 7 if show_std_tile else 6
    narrow_columns = 4 if show_std_tile else 3
    std_tile = f"""
    <div class="card std-keywords" onclick="goTo('sec-technical')">
    <div class="icon">🧩</div>
    <div>
    <div class="card-title">{_t('std_short')}</div>
    <div class="card-value">{std_keywords_count}</div>
    <div class="card-sub">{_t('used_keywords')}</div>
    </div>
    </div>
    """ if show_std_tile else ""
    variables_count = result.summary.get("variables", 0)
    libraries_count = len(getattr(result, "libraries", []))
    resources_count = len(getattr(result, "resources", []))
    executions = getattr(result, "executions", [])
    executions_count = len(executions)
    status_counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for execution in executions:
        status = str(execution.get("status", "")).upper()
        if status in status_counts:
            status_counts[status] += 1
    run_dates = sorted(run.get("generated", "") for run in getattr(result, "execution_runs", []) if run.get("generated"))
    last_run = run_dates[-1].replace("T", " ")[:16] if run_dates else ""
    last_run_html = f"{_t('last_run')}: {escape(last_run)}" if last_run else ""
    script = _SCRIPT.replace("__I18N__", json.dumps(TRANSLATIONS, ensure_ascii=False))
    language_options = "".join(
        f"<div class='lang-option' data-lang='{lang}' onclick=\"setLanguage('{lang}')\">{lang}</div>"
        for lang in LANGUAGES
    )

    html = f"""
    <!DOCTYPE html>
    <html lang="{language}">
    <head>
    <meta charset="utf-8">
    <title>Robot Framework Audit - {folder_name}</title>

    <style>

    * {{
        margin:0;
        padding:0;
        box-sizing:border-box;
    }}

    body {{
        font-family:Segoe UI, Arial, sans-serif;
        background:#f5f7fb;
        color:#1f2937;
        padding:20px 16px;
    }}

    .topbar {{
        display:flex;
        align-items:baseline;
        gap:16px;
        margin-bottom:24px;
    }}

    h1 {{
        font-size:38px;
        font-weight:800;
    }}

    .project-name {{
        font-size:24px;
        color:#6b7280;
    }}

    .summary {{
        display:grid;
        grid-template-columns:repeat({tile_columns}, minmax(0, 1fr));
        gap:12px;
    }}

    @media (max-width: 1400px) {{
        .summary {{
            grid-template-columns:repeat({narrow_columns}, minmax(0, 1fr));
        }}
    }}

    @media (max-width: 900px) {{
        .summary {{
            grid-template-columns:repeat(2, minmax(0, 1fr));
        }}
    }}

    @media (max-width: 600px) {{
        .summary {{
            grid-template-columns:1fr;
        }}
    }}

    .card {{
        background:white;
        min-width:0;
        border-radius:18px;
        padding:18px 14px;
        display:flex;
        align-items:center;
        gap:12px;
        border:1px solid #edf0f5;
        box-shadow:0 4px 12px rgba(0,0,0,.06);
        transition:.2s;
    }}

    .card:hover {{
        transform:translateY(-4px);
        box-shadow:0 10px 18px rgba(0,0,0,.08);
    }}

    .icon {{
        width:46px;
        height:46px;
        flex-shrink:0;
        border-radius:50%;
        display:flex;
        justify-content:center;
        align-items:center;
        color:white;
        font-size:21px;
        font-weight:bold;
    }}

    .tests .icon {{ background:#22c55e; }}
    .keywords .icon {{ background:#3b82f6; }}
    .std-keywords .icon {{ background:#64748b; }}
    .variables .icon {{ background:#f59e0b; }}
    .libraries .icon {{ background:#7c3aed; }}
    .resources .icon {{ background:#06b6d4; }}
    .executions .icon {{ background:#ef4444; }}

    .exec-stats {{
        display:flex;
        gap:8px;
        font-size:13px;
        font-weight:700;
    }}

    .exec-stats span {{
        padding:4px 10px;
        border-radius:999px;
        color:white;
    }}

    .exec-total {{ background:#374151; }}
    .exec-pass {{ background:#22c55e; }}
    .exec-fail {{ background:#ef4444; }}
    .exec-skip {{ background:#eab308; }}

    .card-title {{
        font-size:18px;
        font-weight:700;
    }}

    .card-value {{
        font-size:34px;
        font-weight:800;
        line-height:1;
        margin-top:4px;
    }}

    .card-sub {{
        font-size:13px;
        color:#6b7280;
        margin-top:4px;
    }}

    .artifact-links {{ display:flex; flex-wrap:wrap; gap:10px; min-width:0; }}
    .artifact-link {{
        display:inline-block;
        max-width:100%;
        padding:10px 14px;
        border-radius:999px;
        background:#ffe4de;
        color:#b93826;
        overflow-wrap:anywhere;
        text-decoration:none;
        font-size:14px;
        font-weight:600;
    }}
    .artifact-link:hover {{ background:#fecaca; text-decoration:underline; }}

    .search-wrap {{
        margin:24px 0;
        display:flex;
        gap:10px;
        flex-wrap:wrap;
        align-items:center;
    }}

    .search {{
        width:420px;
        max-width:100%;
        padding:14px 16px;
        border-radius:14px;
        border:1px solid #dbe2ea;
        background:white;
        font-size:15px;
        outline:none;
    }}

    .view-action {{
        padding:14px 16px;
        border:1px solid #dbe2ea;
        border-radius:14px;
        background:white;
        color:#374151;
        font-size:14px;
        font-weight:700;
        cursor:pointer;
    }}

    .view-action:hover {{
        border-color:#94a3b8;
        background:#f8fafc;
    }}

    .section {{
        margin-top:28px;
    }}

    .section h2 {{
        font-size:26px;
        margin-bottom:14px;
    }}

    .box {{
        background:white;
        border-radius:18px;
        padding:18px;
        margin-bottom:14px;
        border:1px solid #edf0f5;
        box-shadow:0 4px 12px rgba(0,0,0,.06);
        transition:.2s;
    }}

    .box:hover {{
        transform:translateY(-3px);
        box-shadow:0 10px 18px rgba(0,0,0,.08);
    }}

    .sub-box {{
        background:#f8fafc;
        box-shadow:none;
        padding:12px 14px;
        margin:10px 0 0 0;
    }}

    .sub-box:hover {{
        transform:none;
        box-shadow:none;
        border-color:#cbd5e1;
    }}

    .header {{
        display:flex;
        justify-content:space-between;
        align-items:center;
        gap:18px;
        cursor:pointer;
    }}

    .file {{
        font-size:16px;
        font-weight:700;
    }}

    .path {{
        font-size:13px;
        color:#6b7280;
        margin-top:4px;
    }}

    .count {{
        font-size:14px;
        font-weight:700;
        color:#374151;
    }}

    .content {{
        display:none;
        margin-top:16px;
        padding-top:14px;
        border-top:1px solid #edf0f5;
    }}

    .pills {{
        display:flex;
        flex-wrap:wrap;
        gap:10px;
    }}

    .file-pill {{
        display:inline-block;
        padding:10px 16px;
        border-radius:999px;
        margin:8px 10px 0 0;
        font-size:14px;
        font-weight:600;
    }}

    .test-pill {{
        background:#dcfce7;
        color:#166534;
    }}

    .keyword-pill {{
        background:#dbeafe;
        color:#1d4ed8;
    }}

    .std-keyword-pill {{
        background:#fee2e2;
        color:#b91c1c;
    }}

    .keyword-detail {{ display:inline-block; position:relative; margin:8px 10px 0 0; }}
    .keyword-detail summary {{ cursor:pointer; display:inline-flex; align-items:center; gap:8px; margin:0; }}
    .keyword-detail summary::-webkit-details-marker {{ display:none; }}
    .usage-count {{ display:inline-flex; align-items:center; justify-content:center; min-width:30px; height:22px; padding:0 5px; border-radius:4px; background:#e5e7eb; color:#374151; font-size:11px; font-weight:800; white-space:nowrap; cursor:help; }}
    .usage-count.unused-count {{ background:#fef3c7; color:#92400e; }}
    .keyword-collision {{ margin:0 0 8px; padding:6px 8px; border-radius:6px; background:#fef3c7; color:#92400e; font-size:12px; font-weight:600; }}
    .keyword-detail:has(.keyword-collision) > summary {{ outline:2px solid #f59e0b; }}
    .usage-count:focus-visible {{ outline:2px solid #d97706; outline-offset:2px; }}
    .box:has(.keyword-detail[open]) {{ position:relative; z-index:20; transform:none; }}
    .keyword-detail[open] {{ z-index:5; }}
    .keyword-callout {{ position:fixed; z-index:100; top:12px; left:12px; width:min(340px, calc(100vw - 40px)); max-height:calc(100vh - 24px); overflow:auto; padding:12px; background:white; color:#1f2937; border:1px solid #cbd5e1; border-radius:8px; box-shadow:0 8px 20px rgba(15,23,42,.16); }}
    .keyword-callout-header {{ display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:8px; }}
    .keyword-callout strong {{ font-size:13px; }}
    .keyword-child.call-user {{ color:#1d4ed8; font-weight:700; }}
    .keyword-child.call-technical {{ color:#b91c1c; font-weight:700; }}
    .keyword-child.call-unresolved {{ color:#b91c1c; font-weight:700; }}
    .keyword-pin {{ padding:4px 8px; border:1px solid #cbd5e1; border-radius:4px; background:white; color:#374151; cursor:pointer; }}
    .keyword-pin {{ width:32px; height:30px; display:inline-flex; align-items:center; justify-content:center; padding:5px; }}
    .keyword-pin svg {{ width:16px; height:16px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }}
    .keyword-pin:hover, .keyword-detail.pinned .keyword-pin {{ background:#e2e8f0; }}
    .keyword-child {{ display:inline-flex; align-items:center; gap:6px; margin:3px 4px 3px 0; padding:4px 7px; background:#f1f5f9; color:#374151; border-radius:4px; font-size:12px; }}
        .suite-meta {{ display:flex; flex-wrap:wrap; align-items:center; gap:7px; margin-top:6px; }}
        .suite-type, .suite-ddt-result {{ display:inline-block; padding:3px 7px; border-radius:4px; background:#f1f5f9; color:#374151; font-size:12px; font-weight:600; }}
        .suite-ddt-filename {{ color:#1d4ed8; font-weight:700; }}
        .suite-ddt-filename.goto-code {{ width:auto; height:auto; margin:0; padding:0; border:0; background:transparent; font:inherit; vertical-align:baseline; }}
        .suite-ddt-filename.goto-code:hover {{ text-decoration:underline; }}
        .suite-ddt-result.missing {{ background:#fef3c7; color:#92400e; }}
    .test-call-list {{ display:flex; flex-wrap:wrap; gap:4px; margin-top:6px; }}
    .test-call-entry {{ padding:9px 0; border-bottom:1px solid #edf0f5; }}
    .test-call-entry:last-child {{ border-bottom:0; }}
    .test-call-name {{ font-weight:700; color:#1f2937; }}

    .section h2 {{ border-left:6px solid var(--accent, #9ca3af); padding-left:12px; }}
    #sec-settings {{ --accent:#7c3aed; }}
    #sec-tests {{ --accent:#22c55e; }}
    #sec-keywords {{ --accent:#3b82f6; }}
    #sec-technical {{ --accent:#dc2626; }}
    #sec-variables {{ --accent:#f59e0b; }}
    #sec-tags {{ --accent:#ec4899; }}
    #sec-executions {{ --accent:#d9463c; }}

    .var-pill {{
        background:#fef3c7;
        color:#b45309;
    }}

    .lib {{
        background:#f3e8ff;
        color:#6d28d9;
    }}

    .res {{
        background:#ccfbf1;
        color:#0f766e;
    }}

    .tag {{
        background:#fce7f3;
        color:#be185d;
    }}

    .empty {{
        color:#9ca3af;
    }}

    .card {{ cursor:pointer; }}
    .section {{ scroll-margin-top:16px; }}

    .search-box {{ position:relative; display:flex; align-items:center; }}
    .search-box .search {{ padding-right:40px; }}
    .search-clear {{
        position:absolute;
        right:10px;
        border:none;
        background:none;
        font-size:18px;
        color:#6b7280;
        cursor:pointer;
        visibility:hidden;
    }}
    .search-clear:hover {{ color:#1f2937; }}
    .search-button {{ background:#3b82f6; border-color:#3b82f6; color:white; }}
    .search-button:hover {{ background:#2563eb; border-color:#2563eb; }}

    .lang-selector {{ margin-left:auto; position:relative; align-self:center; }}
    .lang-button {{ border:none; background:none; font-size:26px; cursor:pointer; }}
    .lang-menu {{
        display:none;
        position:absolute;
        right:0;
        top:100%;
        min-width:90px;
        padding:6px 0;
        background:white;
        border:1px solid #dbe2ea;
        border-radius:12px;
        box-shadow:0 10px 18px rgba(0,0,0,.08);
        z-index:10;
    }}
    .lang-menu.open {{ display:block; }}
    .lang-option {{ padding:6px 16px; color:#9ca3af; cursor:pointer; }}
    .lang-option:hover {{ background:#f3f4f6; }}
    .lang-option.selected {{ color:#1f2937; font-weight:700; }}

    </style>
    {script}
    {_REPO_STYLE}
    {THEME_STYLE}
    </head>

    <body>

    <div class="topbar">
        <h1>{_t('title')}</h1>
        <div class="project-name" style="font-size:48px;font-weight:800;letter-spacing:1.5px;line-height:1.1;">{folder_name}</div>
        <div class="lang-selector">
            {THEME_BUTTON}
            <button class="lang-button" type="button" onclick="toggleLanguageMenu(event)" title="Language" data-i18n-title="language">&#127760;</button>
            <div id="lang-menu" class="lang-menu">{language_options}</div>
        </div>
    </div>
    {THEME_SCRIPT}

    <div class="report-tabs" role="tablist">
    <button type="button" class="report-tab active" data-tab="audit" onclick="showReportTab('audit')">{_t('tab_audit')}</button>
    <button type="button" class="report-tab" data-tab="repo" onclick="showReportTab('repo')">{_t('tab_repository')}</button>
    <button type="button" class="report-tab" data-tab="analysis" onclick="showReportTab('analysis')">{escape(_analysis_copy(language)['tab'])}</button>
    </div>

    <div id="tab-audit" class="tab-panel">

    <div class="summary">

    <div class="card libraries" onclick="goTo('sec-settings', 'libs')">
    <div class="icon">📦</div>
    <div>
    <div class="card-title">{_t('libraries')}</div>
    <div class="card-value">{libraries_count}</div>
    <div class="card-sub">{_t('imported_libraries')}</div>
    </div>
    </div>

    <div class="card resources" onclick="goTo('sec-settings', 'res')">
    <div class="icon">📄</div>
    <div>
    <div class="card-title">{_t('resources')}</div>
    <div class="card-value">{resources_count}</div>
    <div class="card-sub">{_t('resource_files')}</div>
    </div>
    </div>

    <div class="card tests" onclick="goTo('sec-tests')">
    <div class="icon">✔</div>
    <div>
    <div class="card-title">{_t('tests')}</div>
    <div class="card-value">{tests_count}</div>
    <div class="card-sub">{_t('test_cases')}</div>
    </div>
    </div>

    <div class="card keywords" onclick="goTo('sec-keywords')">
    <div class="icon">⚙</div>
    <div>
    <div class="card-title">{_t('keywords')}</div>
    <div class="card-value">{keywords_count}</div>
    <div class="card-sub">{_t('defined_keywords')}</div>
    </div>
    </div>
    {std_tile}

    <div class="card variables" onclick="goTo('sec-variables')">
    <div class="icon">$</div>
    <div>
    <div class="card-title">{_t('variables')}</div>
    <div class="card-value">{variables_count}</div>
    <div class="card-sub">{_t('defined_variables')}</div>
    </div>
    </div>

    <div class="card executions" onclick="goTo('sec-executions')">
    <div class="icon">▶</div>
    <div>
    <div class="card-title">{_t('executions')}</div>
    <div class="card-value">{executions_count}</div>
    <div class="card-sub">{_t('executed_tests')}</div>
    </div>
    </div>

    </div>

    <div class="search-wrap">
    <div class="search-box">
    <input id="search" class="search" placeholder="Search..." data-i18n-placeholder="search_placeholder" oninput="updateClearButton()" onkeydown="if(event.key === 'Enter') runSearch()">
    <button id="search-clear" class="search-clear" type="button" onclick="clearSearch()" title="Clear search" data-i18n-title="clear_search">&#10005;</button>
    </div>
    <button class="view-action search-button" type="button" onclick="runSearch()">{_t('search')}</button>
    <button class="view-action" type="button" onclick="setAllSections(true)">{_t('expand_all')}</button>
    <button class="view-action" type="button" onclick="setAllSections(false)">{_t('collapse_all')}</button>
    </div>
    """

    idx = 0

    # SETTINGS
    html += f"<div class='section' id='sec-settings'><h2>{_t('settings')}</h2>"

    libs = getattr(result, "libraries", [])
    html += f"""
    <div class="box">
    <div class="header" onclick="toggle('libs')">
    <div class="file">{_t('libraries')}</div>
    <div class="count">{libraries_count} {_t('c_libraries')}</div>
    </div>
    <div class="content" id="libs">
    """

    if libs:
        for lib in sorted(
            libs,
            key=lambda library: os.path.basename(str(library.get("name", "")).replace("\\", "/")).casefold(),
        ):
            library_name = str(lib.get("name", ""))
            library_label = os.path.basename(library_name.replace("\\", "/"))
            usage_badge = _setting_usage_badge(library_name, "libraries", settings_usage, translations)
            html += f"<span class='file-pill lib'>{escape(library_label)}{usage_badge}</span>"
    else:
        html += f"<div class='empty'>{_t('no_libraries')}</div>"

    html += "</div></div>"

    res_list = getattr(result, "resources", [])
    html += f"""
<div class="box">
<div class="header" onclick="toggle('res')">
<div class="file">{_t('resources')}</div>
<div class="count">{resources_count} {_t('c_resources')}</div>
</div>
<div class="content" id="res">
"""

    if res_list:
        for res in sorted(
            res_list,
            key=lambda resource: str(resource.get("name", "")).replace("\\", "/").casefold(),
        ):
            resource_name = str(res.get("name", "")).replace("\\", "/")
            usage_badge = _setting_usage_badge(res.get("name", ""), "resources", settings_usage, translations)
            html += f"<span class='file-pill res'>{escape(resource_name)}{usage_badge}</span>"
    else:
        html += f"<div class='empty'>{_t('no_resources')}</div>"

    html += "</div></div></div>"

    # SUITES / TESTS
    html += f"<div class='section' id='sec-tests'><h2>{_t('suites_tests')}</h2>"

    suite_files = [item for item in result.files if item["type"] == "suite"]

    if not suite_files:
        html += f"""
    <div class="box">
    <div class="header" onclick="toggle('empty-suites')">
    <div class="file">{_t('suites_tests')}</div>
    <div class="count">0 {_t('c_tests')}</div>
    </div>
    <div class="content" id="empty-suites">
    <div class='empty'>{_t('no_suites')}</div>
    </div>
    </div>
    """

    for f in suite_files:

        cid = f"s{idx}"
        idx += 1

        suite_name = escape(str(f.get("name", "N/A")))
        full_path = escape(_relative_path(f.get("file", "N/A"), project_root))
        count = f.get("test_count", len(f.get("tests", [])))

        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('{cid}')">
        <div>
        <div class="file">{suite_name}</div>
        <div class="path">{full_path}{_goto_button(translations, path=_relative_path(f.get("file", ""), project_root))}</div>
        <div class="suite-meta">{_suite_metadata(f, translations, project_root)}</div>
        </div>
        <div class="count">{count} {_t('c_tests')}</div>
        </div>

        <div class="content" id="{cid}">
        """

        for t in f.get("tests", []):
            html += _test_call_popup(t, f.get("file"), test_calls, translations, _relative_path(f.get("file", ""), project_root))

        html += "</div></div>"

    html += "</div>"

    # KEYWORDS
    html += f"<div class='section' id='sec-keywords'><h2>{_t('keywords')}</h2>"

    keyword_files = [item for item in result.files if item["type"] == "keywords" and item.get("keyword_type") != "technical"]

    if not keyword_files:
        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('empty-keywords')">
        <div class="file">{_t('keywords')}</div>
        <div class="count">0 {_t('c_keywords')}</div>
        </div>
        <div class="content" id="empty-keywords">
        <div class='empty'>{_t('no_keywords')}</div>
        </div>
        </div>
        """

    for f in keyword_files:
        cid = f"k{idx}"
        idx += 1
        full_path = str(f.get("file", ""))
        filename = os.path.basename(full_path)
        count = len(f.get("values", []))
        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('{cid}')">
        <div>
        <div class="file">{escape(filename)}</div>
        <div class="path">{escape(_relative_path(full_path, project_root))}{_goto_button(translations, path=_relative_path(full_path, project_root))}</div>
        </div>
        <div class="count">{count} {_t('c_keywords')}</div>
        </div>
        <div class="content" id="{cid}">
        """
        for k in f.get("values", []):
            html += _keyword_pill(k, "keyword-pill", usage_counts, keyword_calls, usage_files, definition_files, translations, full_path, project_root)
        html += "</div></div>"
    html += "</div>"

    # TECHNICAL KEYWORDS
    technical_keyword_files = [item for item in result.files if item["type"] == "keywords" and item.get("keyword_type") == "technical"]
    if technical_keyword_files:
        html += f"<div class='section' id='sec-technical'><h2>{_t('technical_keywords')}</h2>"
        for f in technical_keyword_files:
            cid = f"tk{idx}"
            idx += 1
            library = escape(str(f.get("library", f.get("file", ""))))
            count = len(f.get("values", []))
            html += f"""
            <div class="box">
            <div class="header" onclick="toggle('{cid}')">
            <div class="file">{library}</div>
            <div class="count">{count} {_t('c_keywords')}</div>
            </div>
            <div class="content" id="{cid}">
            """
            groups = f.get("groups") or {}
            for source, keywords in groups.items():
                if not source:
                    continue
                sub_id = f"tk{idx}"
                idx += 1
                html += f"""
                <div class="box sub-box">
                <div class="header" onclick="toggle('{sub_id}')">
                <div class="file">{escape(source)}</div>
                <div class="count">{len(keywords)} {_t('c_keywords')}</div>
                </div>
                <div class="content" id="{sub_id}">
                """
                for keyword in keywords:
                    html += _keyword_pill(keyword, "std-keyword-pill", usage_counts, keyword_calls, usage_files, definition_files, translations)
                if not keywords:
                    html += f"<div class='empty'>{_t('no_keywords_used')}</div>"
                html += "</div></div>"
            ungrouped = groups.get("", []) if groups else f.get("values", [])
            for keyword in ungrouped:
                html += _keyword_pill(keyword, "std-keyword-pill", usage_counts, keyword_calls, usage_files, definition_files, translations)
            html += "</div></div>"
        html += "</div>"

    # VARIABLES
    html += f"<div class='section' id='sec-variables'><h2>{_t('variables')}</h2>"

    variable_files = [item for item in result.files if item["type"] == "variables"]

    if not variable_files:
        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('empty-variables')">
        <div class="file">{_t('variables')}</div>
        <div class="count">0 {_t('c_variables')}</div>
        </div>
        <div class="content" id="empty-variables">
        <div class='empty'>{_t('no_variables')}</div>
        </div>
        </div>
        """

    for f in variable_files:

        cid = f"v{idx}"
        idx += 1

        full_path = str(f.get("file", ""))
        filename = os.path.basename(full_path)
        count = len(f.get("values", []))

        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('{cid}')">
        <div>
        <div class="file">{escape(filename)}</div>
        <div class="path">{escape(_relative_path(full_path, project_root))}{_goto_button(translations, path=_relative_path(full_path, project_root))}</div>
        </div>
        <div class="count">{count} {_t('c_variables')}</div>
        </div>

        <div class="content" id="{cid}">
        """

        for v in f.get("values", []):
            html += f"<span class='file-pill var-pill'>{escape(str(v))}</span>"

        html += "</div></div>"

    html += "</div>"

    # TAGS
    tags_count = len(result.tags) if hasattr(result, "tags") and result.tags else 0
    html += f"""
    <div class='section' id='sec-tags'>
    <h2>{_t('tags')}</h2>
    <div class="box">
    <div class="header" onclick="toggle('tags')">
    <div class="file">{_t('tags')}</div>
    <div class="count">{tags_count} {_t('c_tags')}</div>
    </div>
    <div class="content" id="tags">
    """
    if hasattr(result, "tags") and result.tags:
        for tag, count in sorted(result.tags.items(), key=lambda x: -x[1]):
            tagged_tests = getattr(result, "tag_tests", {}).get(tag, [])
            html += _tag_test_popup(tag, count, tagged_tests, test_calls, translations)
    else:
        html += f"<div class='empty'>{_t('no_tags')}</div>"
    html += f"""
    </div>
    </div>
    </div>

    <div class='section' id='sec-executions'>
    <h2>{_t('execution_artifacts')}</h2>
    """
    execution_runs = getattr(result, "execution_runs", [])
    artifacts = getattr(result, "artifacts", [])
    embedded = _embedded_artifacts(artifacts) if embed_artifacts else {}
    if execution_runs:
        badges = "".join(
            f"<span class='exec-{status.lower()}'>{status_counts[status]} {status}</span>"
            for status in ("PASS", "FAIL", "SKIP")
        )
        exec_stats = f"""
        <div class="exec-stats">
        <span class="exec-total">{executions_count} TOTAL</span>
        {badges}
        </div>
        """
    else:
        exec_stats = ""

    if execution_runs or artifacts:
        html += f"""
        <div class="box">
        <div class="header" onclick="toggle('execution-results')">
        <div>
        <div class="file">{_t('test_results')}</div>
        <div class="path">{last_run_html}</div>
        </div>
        {exec_stats}
        </div>
        <div class="content" id="execution-results">
        """
    if artifacts:
        grouped_artifacts = {}
        for artifact in artifacts:
            artifact_path = str(artifact.get("path", ""))
            directory = os.path.dirname(artifact_path) or "."
            key = os.path.basename(artifact_path).lower()
            grouped_artifacts.setdefault(directory, {}).setdefault(key, set()).add(artifact_path)
        for folder_index, (directory, folder_artifacts) in enumerate(sorted(grouped_artifacts.items())):
            folder_id = f"artifact-folder-{folder_index}"
            folder_name = os.path.basename(os.path.normpath(directory)) or directory
            folder_path_count = sum(len(paths) for paths in folder_artifacts.values())
            html += f"""
            <div class="box sub-box">
            <div class="header" onclick="toggle('{folder_id}')">
            <div>
            <div class="file">{escape(folder_name)}</div>
            <div class="path">{escape(_relative_path(directory, project_root))}</div>
            </div>
            <div class="count">{folder_path_count} {_t('path' if folder_path_count == 1 else 'paths')}</div>
            </div>
            <div class="content" id="{folder_id}">
            """
            for artifact_index, (filename, paths) in enumerate(sorted(folder_artifacts.items())):
                artifact_id = f"{folder_id}-file-{artifact_index}"
                html += f"""
                <div class="box sub-box">
                <div class="header" onclick="toggle('{artifact_id}')">
                <div class="file">{escape(filename)}</div>
                <div class="count">{len(paths)} {_t('path' if len(paths) == 1 else 'paths')}</div>
                </div>
                <div class="content" id="{artifact_id}">
                <div class="artifact-links">
                """
                for artifact_path in sorted(paths):
                    relative_link = _relative_path(artifact_path, report_dir)
                    artifact_url = Path(artifact_path).resolve().as_uri() if os.path.isabs(relative_link) else quote(relative_link)
                    item = embedded.get(_normalized_path(artifact_path))
                    embedded_attr = f" data-artifact='{item['id']}'" if item else ""
                    badge = f"<span class='artifact-embedded'>{_t('artifact_embedded')}</span>" if item else ""
                    html += f"<a class='artifact-link' href='{escape(artifact_url)}'{embedded_attr}>{escape(_relative_path(artifact_path, project_root))}{badge}</a>"
                html += "</div></div></div>"
            html += "</div></div>"
    elif execution_runs:
        html += f"<div class='empty'>{_t('no_artifacts')}</div>"
    if execution_runs or artifacts:
        html += "</div></div>"
    else:
        html += f"<div class='box'><div class='empty'>{_t('no_artifacts')}</div></div>"
    html += "</div></div>"
    html += _analysis_panel(analysis_data, language)
    html += _repository_panel(repo_data)
    if embedded:
        artifact_json = json.dumps(
            {
                item["id"]: {
                    "name": item["name"], "dir": item["dir"], "content": item["content"],
                    "path": _relative_path(item["source"], project_root),
                }
                for item in embedded.values()
            },
            ensure_ascii=False,
        ).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        html += f'<script type="application/json" id="artifact-data">{artifact_json}</script>{_ARTIFACT_SCRIPT}'
    html += """
    </body>
    </html>
    """
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)