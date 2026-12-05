"""Heuristic detection of hard-coded credentials. Matched values are never kept."""

import os
import re

KINDS = ("password", "api_key", "private_key", "secret", "token", "url_credentials", "username")
SENSITIVE_KINDS = frozenset(KINDS) - {"username"}

SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "site-packages", "results", "output", "outputs",
    "__pycache__", ".tox", ".mypy_cache", ".pytest_cache", ".idea", ".vscode",
}
ROBOT_EXTENSIONS = (".robot", ".resource")
CONFIG_EXTENSIONS = (".py", ".yaml", ".yml", ".json", ".ini", ".cfg", ".toml", ".properties")
MAX_FILE_BYTES = 1_000_000
MAX_FINDINGS = 1000

# Names that describe a locator, message or limit rather than a credential.
IGNORED_WORDS = {
    "field", "input", "button", "btn", "locator", "selector", "xpath", "css", "url", "uri", "link",
    "label", "text", "title", "placeholder", "message", "msg", "error", "errors", "page", "form",
    "section", "tab", "box", "textbox", "checkbox", "icon", "count", "length", "min", "max", "file",
    "path", "dir", "id", "expired", "invalid", "missing", "required", "hint", "rules", "policy",
}
KIND_WORDS = (
    ("password", {"password", "passwd", "pwd", "passphrase", "mdp"}),
    ("api_key", {"apikey", "accesskey", "clientsecret"}),
    ("private_key", {"privatekey"}),
    ("secret", {"secret", "secrets", "secretkey"}),
    ("token", {"token", "jwt", "bearer"}),
    ("username", {"username", "user", "login", "userid", "utilisateur", "identifiant"}),
)
PLACEHOLDERS = {"none", "null", "true", "false", "empty", "n/a", "tbd", "todo", "...", "your_password", "password_here"}
LOCATOR_PREFIX = re.compile(
    r"(?i)^(id|name|css|xpath|class|link|partial link|tag|dom|jquery|data|text|identifier|"
    r"accessibility_id|android|ios|sizzle)\s*[=:]"
)
VARIABLE = re.compile(r"^[$@&]\{\s*([^{}]+?)\s*\}\s*=?$")
NAMED_ARGUMENT = re.compile(r"^(?P<key>[A-Za-z_][\w. -]{0,40}?)=(?P<value>.*)$")
SET_VARIABLE = {"set variable"}
SCOPE_SETTERS = {"set suite variable", "set test variable", "set global variable", "set task variable", "set local variable"}
INPUT_KEYWORDS = {"input text", "input password", "type", "type text", "type secret", "fill text", "fill secret"}
SECRET_INPUT_KEYWORDS = {"input password", "type secret", "fill secret"}
CONFIG_ASSIGNMENT = re.compile(
    r"""^\s*(?:-\s+)?(?:export\s+)?["']?(?P<name>[A-Za-z_][\w.\-]*)["']?\s*[:=]\s*(?P<value>.+?)\s*,?\s*$"""
)
PYTHON_LITERAL = re.compile(r"""^[rbu]?(["'])(?P<inner>.*)\1$""")
KNOWN_SECRETS = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("api_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[abprs]-[A-Za-z0-9-]{10,})")),
    ("token", re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}")),
    ("token", re.compile(r"(?i)\bbearer\s+(?![$%@&]\{)[A-Za-z0-9._~+/=-]{20,}")),
    ("token", re.compile(r"(?i)authorization.*\bbasic\s+[A-Za-z0-9+/]{16,}={0,2}")),
)
URL_CREDENTIALS = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:(?P<password>[^/\s@]+)@", re.IGNORECASE)


def classify_name(name, ignore_descriptors=True):
    words = re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(name)).lower())
    if not words:
        return None
    joined = {"".join(pair) for pair in zip(words, words[1:])}
    words = set(words) | joined
    if ignore_descriptors and words & IGNORED_WORDS:
        return None
    for kind, vocabulary in KIND_WORDS:
        if words & vocabulary:
            return kind
    return None


def is_literal(value):
    text = str(value).strip().strip("\"'").strip()
    if not text or text.casefold() in PLACEHOLDERS:
        return False
    if re.search(r"[$%@&]\{", text) or text[0] in "$<{!*" or text[-1] == ">":
        return False
    if re.fullmatch(r"[xX*]+", text) or LOCATOR_PREFIX.match(text) or text.startswith(("//", "(//", "#")):
        return False
    return True


def _locator_text(cell):
    return LOCATOR_PREFIX.sub("", cell, count=1)


def _robot_findings(lines):
    section = ""
    for number, raw in enumerate(lines, 1):
        stripped = raw.strip()
        header = re.match(r"^\*+\s*([^*]+?)\s*\**\s*$", stripped)
        if header:
            section = header.group(1).casefold()
            continue
        cells = [cell for cell in re.split(r"\t+| {2,}", stripped) if cell]
        if not cells or cells[0].startswith("#"):
            continue
        head, found = cells[0], []

        name = value = None
        variable = VARIABLE.match(head)
        if section.startswith("variable") and variable and len(cells) > 1:
            name, value = variable.group(1), cells[1]
        elif variable and len(cells) > 2 and cells[1].casefold() in SET_VARIABLE:
            name, value = variable.group(1), cells[2]
        elif head.casefold() in SCOPE_SETTERS and len(cells) > 2 and VARIABLE.match(cells[1]):
            name, value = VARIABLE.match(cells[1]).group(1), cells[2]
        elif head == "VAR" and len(cells) > 2 and VARIABLE.match(cells[1]):
            name, value = VARIABLE.match(cells[1]).group(1), cells[2]
        elif head.casefold() == "set environment variable" and len(cells) > 2:
            name, value = cells[1], cells[2]
        if name and is_literal(value) and classify_name(name):
            found.append((classify_name(name), name))

        if head.casefold() in INPUT_KEYWORDS and len(cells) > 2 and is_literal(cells[2]):
            kind = "password" if head.casefold() in SECRET_INPUT_KEYWORDS else classify_name(
                _locator_text(cells[1]), ignore_descriptors=False,
            )
            if kind:
                found.append((kind, ""))

        for cell in cells[1:]:
            named = NAMED_ARGUMENT.match(cell)
            if named and is_literal(named.group("value")) and classify_name(named.group("key")):
                found.append((classify_name(named.group("key")), named.group("key").strip()))

        found.extend(_pattern_findings(raw))
        yield from ((number, kind, label) for kind, label in found)


def _pattern_findings(line):
    found = [(kind, "") for kind, pattern in KNOWN_SECRETS if pattern.search(line)]
    url = URL_CREDENTIALS.search(line)
    if url and is_literal(url.group("password")):
        found.append(("url_credentials", ""))
    return found


def _config_findings(lines, python):
    for number, raw in enumerate(lines, 1):
        stripped = raw.strip()
        found = _pattern_findings(raw)
        match = None if stripped.startswith(("#", ";", "//")) else CONFIG_ASSIGNMENT.match(raw)
        if match:
            value = match.group("value").strip()
            literal = PYTHON_LITERAL.match(value)
            if python and not literal:
                value = ""
            elif literal:
                value = literal.group("inner")
            kind = classify_name(match.group("name"))
            if kind and is_literal(value):
                found.append((kind, match.group("name")))
        yield from ((number, kind, label) for kind, label in found)


def _read_lines(path):
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return []
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read().splitlines()
    except OSError:
        return []


def find_secrets(root):
    """Return hard-coded credential locations as {kind, name, path, line}, never the values."""
    if not root or not os.path.isdir(root):
        return []
    results, seen = [], set()
    for current, directories, names in os.walk(root):
        directories[:] = sorted(name for name in directories if name.casefold() not in SKIP_DIRS)
        for name in sorted(names):
            lowered = name.casefold()
            robot = lowered.endswith(ROBOT_EXTENSIONS)
            if not (robot or lowered.endswith(CONFIG_EXTENSIONS) or lowered.startswith(".env")):
                continue
            path = os.path.join(current, name)
            lines = _read_lines(path)
            matches = _robot_findings(lines) if robot else _config_findings(lines, lowered.endswith(".py"))
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            for line, kind, label in matches:
                if (relative, line, kind) in seen:
                    continue
                seen.add((relative, line, kind))
                results.append({"kind": kind, "name": label[:60], "path": relative, "line": line})
                if len(results) >= MAX_FINDINGS:
                    return results
    return results
