import os
import ast
import pkgutil
import re
import sys
import unicodedata
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
try:
    import yaml as _yaml
except ImportError:
    _yaml = None

try:
    from openpyxl import load_workbook as _load_workbook
except ImportError:
    _load_workbook = None

try:
    from robot.libdocpkg.builder import LibraryDocBuilder
except ImportError:
    LibraryDocBuilder = None


def _iter_robot_files(path):
    for file in iter_files(path):
        if file.endswith((".robot", ".resource")):
            yield file


def _split_cells(raw_line):
    stripped = raw_line.strip()
    if stripped.startswith("|") and stripped.endswith("|"):
        return [cell.strip() for cell in stripped.strip("|").split("|") if cell.strip()]
    return [cell for cell in re.split(r"\s{2,}|\t", stripped) if cell]


def _keyword_key(name):
    return re.sub(r"[ _]+", " ", str(name or "").strip()).casefold()


def _kw_lookup(name):
    # Robot matches keyword names ignoring case, spaces and underscores.
    return re.sub(r"[\s_]+", "", str(name or "")).casefold()


def _resolve_user_keyword_call(name, keyword_names):
    call_key = re.sub(r"[\s_]+", " ", str(name or "").strip()).casefold()
    matches = []
    for keyword in keyword_names:
        keyword_name = str(keyword or "").strip().casefold()
        parts = re.split(r"(\$\{[^}]+\})", keyword_name)
        embedded_pattern = "".join(
            ".+?" if re.fullmatch(r"\$\{[^}]+\}", part)
            else re.escape(re.sub(r"[\s_]+", " ", part))
            for part in parts
        )
        keyword_key = re.sub(r"[\s_]+", " ", keyword_name).strip()
        if (
            ("${" in keyword_name and re.fullmatch(embedded_pattern, call_key))
            or call_key == keyword_key
            or call_key.startswith(keyword_key + " ")
        ):
            matches.append(keyword)
    return max(matches, key=lambda keyword: len(_kw_lookup(keyword))) if matches else None


_ROBOT_CONTROL_KEYWORDS = {"if", "else", "elseif", "else if", "for", "while", "try", "except", "finally", "end",
                           "break", "continue", "return", "var", "group"}
_BDD_PREFIXES = tuple(sorted((
    "ou bien etant donne que", "ou bien etant donnee que",
    "ou bien etant donnes que", "ou bien etant donnees que",
    "etant donne que", "etant donnee que",
    "etant donnes que", "etant donnees que", "etant donne", "etant donnee",
    "etant donnes", "etant donnees", "given that", "given", "when", "then",
    "and", "but", "lorsque", "quand", "alors", "mais", "ou bien", "et", "ou",
), key=len, reverse=True))
_ASSIGNMENT = re.compile(r"[$@&]\{.+\}\s*=?")
_FIXTURE_SETTINGS = {"suite setup", "suite teardown", "test setup", "test teardown", "test template",
                     "task setup", "task teardown", "task template"}
_FIXTURE_BRACKETS = {"[setup]", "[teardown]", "[template]"}


def _fixture_calls(cells):
    if len(cells) < 2:
        return []
    return [name for name in _called_keywords(cells[1:]) if name.casefold() != "none"]


def _strip_bdd_prefix(name):
    normalized = "".join(
        char for char in unicodedata.normalize("NFD", str(name or "")).casefold()
        if not unicodedata.combining(char)
    )
    for prefix in _BDD_PREFIXES:
        if normalized.startswith(prefix) and (
            len(normalized) == len(prefix)
            or normalized[len(prefix)].isspace()
            or normalized[len(prefix)] in ",;:"
        ):
            return str(name)[len(prefix):].lstrip(" \t,;:")
    return name


def _called_keyword(cells):
    """Return the keyword cell after optional Robot Framework assignments."""
    for cell in cells:
        if _ASSIGNMENT.fullmatch(cell):
            continue
        if _keyword_key(cell) in _ROBOT_CONTROL_KEYWORDS:
            return None
        return _strip_bdd_prefix(cell)
    return None


def _called_keywords(cells):
    call_cells = [cell for cell in cells if not _ASSIGNMENT.fullmatch(cell)]
    called = _called_keyword(call_cells)
    if not called:
        return []
    names = [called]
    key = _keyword_key(called)
    args = call_cells[1:]

    if key == "run keywords":
        if any(_keyword_key(cell) == "and" for cell in args):
            names.extend(_split_and_first(args))
        else:
            names.extend(args)
    elif key in ("run keyword if", "run keyword unless", "run keyword and return if"):
        names.extend(_conditional_branches(args))
    elif key in ("run keyword if test failed", "run keyword if test passed", "run keyword if all tests passed",
                 "run keyword if any tests failed", "run keyword if timeout occurred"):
        names.extend(args[:1])
    elif key in ("wait until keyword succeeds",):
        names.extend(args[2:3])
    elif key in ("repeat keyword", "run keyword and expect error"):
        names.extend(args[1:2])
    elif key.startswith("run keyword"):
        names.extend(args[:1])

    names = [name for name in names if name and not re.match(r"[$@&%]\{", name)]
    return list(dict.fromkeys(names))


def _split_and_first(args):
    """First cell of each AND-separated group of a Run Keywords call."""
    names, at_start = [], True
    for cell in args:
        if _keyword_key(cell) == "and":
            at_start = True
        elif at_start:
            names.append(cell)
            at_start = False
    return names


def _conditional_branches(args):
    """Keyword names of the IF / ELSE IF / ELSE branches of a Run Keyword If call."""
    names = []
    index = 1  # args[0] is the condition
    if len(args) > 1:
        names.append(args[1])
    while index < len(args):
        marker = _keyword_key(args[index])
        if marker == "else if" and index + 2 < len(args):
            names.append(args[index + 2])
            index += 3
        elif marker == "else" and index + 1 < len(args):
            names.append(args[index + 1])
            index += 2
        else:
            index += 1
    return names


def _library_label(name):
    normalized = str(name or "").replace("\\", "/")
    return os.path.basename(normalized) or str(name or "")


def _filter_key(name):
    return re.sub(r"[ _\-]+", " ", str(name or "").strip()).casefold()


def _matches_library_filter(library, library_filter):
    if not library_filter:
        return True
    wanted = _filter_key(library_filter)
    candidates = [library, _library_label(library)]
    return any(_filter_key(candidate) == wanted for candidate in candidates)


def _is_python_library(name):
    return _library_label(name).casefold().endswith(".py")


def _resource_display_name(name, source_file, scan_root):
    raw = str(name or "").strip().replace("\\", "/").replace("${/}", "/")
    resolved = _resolve_resource_path(name, source_file)
    if resolved is None:
        return raw
    # Project resources are shown by file name; external ones keep their package prefix.
    if _is_within(resolved, scan_root):
        return os.path.basename(resolved)
    if "${CURDIR}" in raw:
        return f"{_resource_package(resolved)}/{os.path.basename(resolved)}"
    return raw


def _normalize_section(stripped_line):
    if not (stripped_line.startswith("***") and stripped_line.endswith("***")):
        return None
    return stripped_line.strip("*").strip().lower()


def _suite_name(file_path):
    filename = Path(file_path).name
    if filename.casefold().endswith(".robot.md"):
        stem = filename[:-len(".robot.md")]
    else:
        stem = Path(file_path).stem
    stem = stem.replace("_", " ").replace("-", " ")
    return " ".join(part if part.isupper() else part.capitalize() for part in stem.split())


def _add_variable_cells(entries, cells):
    if cells[0] == "...":
        if entries:
            entries[-1][1].extend(cells[1:])
        return
    entries.append([cells[0], list(cells[1:])])


def _format_variable(name, values):
    if not values:
        return name
    label = name.rstrip("= ").strip()
    if label.startswith("&{"):
        return f"{label} = {{{', '.join(values)}}}"
    if label.startswith("@{"):
        return f"{label} = [{', '.join(values)}]"
    return f"{label} = {' '.join(values)}"


def _excel_data_row_count(file_path, sheet_name=None):
    if _load_workbook is None:
        return None
    workbook = None
    try:
        workbook = _load_workbook(file_path, read_only=True, data_only=True)
        if sheet_name:
            if sheet_name not in workbook.sheetnames:
                return None
            worksheet = workbook[sheet_name]
        else:
            worksheet = workbook.active
        nonempty_rows = (
            row for row in worksheet.iter_rows(values_only=True)
            if any(value is not None and str(value).strip() for value in row)
        )
        next(nonempty_rows, None)
        return sum(1 for _ in nonempty_rows)
    except Exception:
        return None
    finally:
        if workbook is not None:
            workbook.close()


def _normalized_setting_identity(name, kind):
    raw = str(name or "").strip()
    if kind == "resource" or _is_python_library(raw):
        # Path-style imports differ by prefix (${CURDIR}/, ../); dedupe by file name.
        raw = raw.replace("${/}", "/").replace("\\", "/")
        raw = os.path.basename(raw)
    return raw.casefold()


def _record_setting_usage(usage_map, key, source_file):
    usage = usage_map.setdefault(key, {"count": 0, "files": set()})
    usage["count"] += 1
    usage["files"].add(os.path.basename(source_file))


def _parse_robot_file(file_path):
    tests = []
    keywords = []
    variables = []
    libraries = []
    resources = []
    variable_files = []
    tags = {}
    test_tags = {}
    keyword_tags = {}
    has_gherkin = False
    has_template = False
    data_driver_imported = False
    data_driver_file = None
    data_driver_sheet = None
    test_template = None
    suite_tags = []
    default_tags = []
    section = None
    current_test_tags = []
    current_test = None
    current_keyword = None
    calls = []

    def count_tags(values):
        for tag in dict.fromkeys(values):
            tags[tag] = tags.get(tag, 0) + 1

    def finish_test():
        if current_test is not None:
            applied_tags = list(dict.fromkeys(suite_tags + (current_test_tags or default_tags)))
            count_tags(applied_tags)
            test_tags[current_test] = applied_tags

    try:
        with open(file_path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return {
            "tests": tests,
            "keywords": keywords,
            "variables": variables,
            "libraries": libraries,
            "resources": resources,
            "tags": tags,
            "test_tags": test_tags,
            "keyword_tags": keyword_tags,
            "calls": calls,
            "has_gherkin": has_gherkin,
            "has_template": has_template,
            "data_driver_imported": data_driver_imported,
            "data_driver_file": data_driver_file,
            "data_driver_sheet": data_driver_sheet,
            "test_template": test_template,
        }

    logical_lines = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Fold "..." continuation rows into the row they continue.
        if stripped.startswith("...") and logical_lines and raw_line[:1].isspace():
            logical_lines[-1] = logical_lines[-1].rstrip() + "    " + stripped[3:].strip()
            continue
        logical_lines.append(raw_line)

    for raw_line in logical_lines:
        stripped = raw_line.strip()

        next_section = _normalize_section(stripped)
        if next_section:
            if section in ("test cases", "tasks"):
                finish_test()
                current_test = None
            section = next_section
            current_test_tags = []
            continue

        cells = _split_cells(raw_line.rstrip())
        if not cells:
            continue

        first = cells[0]

        if section == "settings":
            setting = first.lower()
            args = cells[2:] if len(cells) > 2 else []
            if setting == "library" and len(cells) >= 2:
                libraries.append({"name": cells[1], "args": args, "type": "library"})
                if _kw_lookup(cells[1]).split(".", 1)[0] == "datadriver":
                    data_driver_imported = True
                    for argument in args:
                        argument_name, separator, argument_value = argument.partition("=")
                        normalized_argument = _kw_lookup(argument_name)
                        if separator and normalized_argument in ("file", "datafile"):
                            data_driver_file = argument_value.strip().strip("\"'")
                        elif separator and normalized_argument == "sheetname":
                            data_driver_sheet = argument_value.strip().strip("\"'")
                        elif not separator and argument.casefold().endswith((".xlsx", ".xlsm")):
                            data_driver_file = argument.strip().strip("\"'")
            elif setting == "resource" and len(cells) >= 2:
                resources.append({"name": cells[1], "args": args, "type": "resource"})
            elif setting == "variables" and len(cells) >= 2:
                variable_files.append(cells[1])
            elif setting in ("test tags", "force tags"):
                suite_tags.extend(cells[1:])
            elif setting == "default tags":
                default_tags.extend(cells[1:])
            elif setting in _FIXTURE_SETTINGS:
                if setting in ("test template", "task template"):
                    has_template = True
                fixture_names = _fixture_calls(cells)
                if setting in ("test template", "task template") and fixture_names:
                    test_template = fixture_names[0]
                for called in fixture_names:
                    calls.append({"name": called, "test": None, "user_keyword": None})
            continue

        if section == "variables":
            _add_variable_cells(variables, cells)
            continue

        if section == "keywords":
            if raw_line[:1].isspace() or first == "...":
                if raw_line[:1].isspace() and first != "..." and current_keyword and not first.startswith("["):
                    if _strip_bdd_prefix(first) != first:
                        has_gherkin = True
                if raw_line[:1].isspace() and first.lower() == "[tags]" and current_keyword:
                    applied_keyword_tags = list(dict.fromkeys(cells[1:]))
                    count_tags(applied_keyword_tags)
                    keyword_tags[current_keyword] = applied_keyword_tags
                if raw_line[:1].isspace() and first.lower() in _FIXTURE_BRACKETS and current_keyword:
                    for called in _fixture_calls(cells):
                        calls.append({"name": called, "test": None, "user_keyword": current_keyword})
                if raw_line[:1].isspace() and first != "..." and current_keyword and not first.startswith("["):
                    for called in _called_keywords(cells):
                        calls.append({"name": called, "test": None, "user_keyword": current_keyword})
                continue

            if first.startswith("["):
                continue
            keywords.append(first)
            current_keyword = first
            continue

        if section in ("test cases", "tasks"):
            if raw_line[:1].isspace() or first == "...":
                tag_cells = cells[1:] if first.lower() == "[tags]" else []
                if tag_cells:
                    current_test_tags.extend(tag_cells)
                if current_test and first.lower() in ("[template]", "[task template]"):
                    has_template = True
                if raw_line[:1].isspace() and first.lower() in _FIXTURE_BRACKETS and current_test:
                    for called in _fixture_calls(cells):
                        calls.append({"name": called, "test": current_test, "user_keyword": None})
                if raw_line[:1].isspace() and first != "..." and current_test and not first.startswith("["):
                    if _strip_bdd_prefix(first) != first:
                        has_gherkin = True
                    for called in _called_keywords(cells):
                        calls.append({"name": called, "test": current_test, "user_keyword": None})
                continue

            if first.startswith("["):
                continue

            finish_test()
            current_test_tags = []

            tests.append(first)
            current_test = first

    if section in ("test cases", "tasks"):
        finish_test()

    return {
        "tests": tests,
        "keywords": keywords,
        "variables": [_format_variable(name, values) for name, values in variables],
        "libraries": libraries,
        "resources": resources,
        "variable_files": variable_files,
        "tags": tags,
        "test_tags": test_tags,
        "keyword_tags": keyword_tags,
        "calls": calls,
        "has_gherkin": has_gherkin,
        "has_template": has_template,
        "data_driver_imported": data_driver_imported,
        "data_driver_file": data_driver_file,
        "data_driver_sheet": data_driver_sheet,
        "test_template": test_template,
    }

def _summarize_yaml_value(value, depth=1):
    # Show two nesting levels below the variable, then collapse so large data files (e.g. POM) stay readable.
    if isinstance(value, dict):
        if depth > 2:
            return f"{{{len(value)} keys}}"
        return "{" + ", ".join(f"{k}={_summarize_yaml_value(v, depth + 1)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        if all(not isinstance(item, (dict, list)) for item in value):
            return f"[{', '.join(str(item) for item in value)}]"
        if depth > 1:
            return f"[{len(value)} items]"
        return "[" + ", ".join(_summarize_yaml_value(item, depth + 1) for item in value) + "]"
    return str(value)


def _parse_yaml_variable_file(file_path):
    """Extract top-level keys from a YAML variable file as Robot Framework variables."""
    if _yaml is None:
        return []
    try:
        with open(file_path, encoding="utf-8") as handle:
            data = _yaml.safe_load(handle)
    except (OSError, _yaml.YAMLError):
        return []
    if not isinstance(data, dict):
        return []
    variables = []
    for key, value in data.items():
        if isinstance(value, dict):
            items_str = ", ".join(f"{k}={_summarize_yaml_value(v)}" for k, v in value.items())
            variables.append(f"&{{{key}}} = {{{items_str}}}")
        elif isinstance(value, list):
            variables.append(f"@{{{key}}} = {_summarize_yaml_value(value)}")
        else:
            variables.append(f"${{{key}}} = {value}")
    return variables


def iter_files(path):
    if os.path.isfile(path):
        yield path
    else:
        for r,_,f in os.walk(path):
            for x in f:
                yield os.path.join(r,x)

class PythonKeywordScanner:
    def scan(self, path, result):
        for file in iter_files(path):
            if not file.endswith(".py"):
                continue
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(Path(file).read_text(encoding="utf-8"), filename=file)
            except:
                continue

            funcs = [n.name for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]

            if funcs:
                result.files.append({"type":"keywords", "keyword_type":"user", "file":file,"values":funcs})
                result.summary["keywords"] += len(funcs)


def _add_keyword_group(result, library, values):
    group = result.keyword_groups.setdefault(library, [])
    known = {item["name"] for item in group}
    for value in values:
        name = getattr(value, "name", value)
        if name not in known:
            group.append({"name": name, "type": "technical", "library": library})
            known.add(name)


def _register_library_catalog(result, library):
    if not library or _is_python_library(library) or LibraryDocBuilder is None:
        return
    library_key = _keyword_key(library)
    if library_key in result.library_catalog_loaded:
        return
    result.library_catalog_loaded.add(library_key)
    from rf_explorer.utils import load_robot_library_doc

    # Handles import-name mismatches and libraries that need init arguments.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            libdoc, _ = load_robot_library_doc(library)
    except Exception:
        libdoc = None
    if libdoc is None:
        return
    keywords = libdoc.keywords
    result.library_locations[library_key] = (getattr(libdoc, "source", None), getattr(libdoc, "lineno", None))
    for keyword in keywords:
        name = getattr(keyword, "name", keyword)
        result.keyword_catalog.setdefault(_kw_lookup(name), []).append((library, name))
        _record_keyword_source(result, library, name, getattr(keyword, "source", None))
        result.keyword_locations[f"{library_key}::{_kw_lookup(name)}"] = (
            getattr(keyword, "source", None), getattr(keyword, "lineno", None))


def _record_keyword_source(result, library, name, source):
    # Only resource-backed keywords are worth grouping (e.g. a package shipping several .resource files).
    if source and str(source).casefold().endswith((".resource", ".robot")):
        result.keyword_sources[f"{_keyword_key(library)}::{_kw_lookup(name)}"] = os.path.basename(str(source))


def _catalog_matches(result, name):
    matches = result.keyword_catalog.get(_kw_lookup(name))
    if matches or "." not in str(name):
        return matches or []
    # Qualified call: LibraryName.Keyword or ResourceName.Keyword.
    qualifier, short_name = str(name).rsplit(".", 1)
    qualifier = _kw_lookup(qualifier)
    qualified = []
    for library, keyword_name in result.keyword_catalog.get(_kw_lookup(short_name), []):
        source = result.keyword_sources.get(f"{_keyword_key(library)}::{_kw_lookup(keyword_name)}", "")
        if qualifier in (_kw_lookup(library), _kw_lookup(_library_label(library)), _kw_lookup(os.path.splitext(source)[0])):
            qualified.append((library, keyword_name))
    return qualified


def _resolve_resource_path(name, source_file):
    raw = str(name or "").strip()
    raw = raw.replace("${CURDIR}", os.path.dirname(source_file)).replace("${/}", os.sep)
    if not raw or "${" in raw:
        return None
    if os.path.isabs(raw):
        candidates = [raw]
    else:
        # Robot resolves relative resources from the importing file, then from the module search path.
        candidates = [os.path.join(os.path.dirname(source_file), raw)]
        candidates += [os.path.join(entry, raw) for entry in sys.path if entry]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.normpath(os.path.abspath(candidate))
    return None


def _is_within(path, root):
    try:
        return os.path.commonpath([os.path.normcase(path), os.path.normcase(root)]) == os.path.normcase(root)
    except ValueError:
        return False


def _resource_package(resource_path):
    """Name of the package owning an external resource: top folder under a sys.path entry, else its parent folder."""
    for entry in sorted((e for e in sys.path if e), key=len, reverse=True):
        root = os.path.abspath(entry)
        if os.path.isdir(root) and _is_within(resource_path, root):
            parts = os.path.relpath(resource_path, root).split(os.sep)
            if len(parts) > 1:
                return parts[0]
    return os.path.basename(os.path.dirname(resource_path))


def _register_resource_catalog(result, resource_path, visited, direct=True):
    key = os.path.normcase(resource_path)
    already_visited = key in visited
    visited.add(key)
    parsed = _parse_robot_file(resource_path)
    label = _resource_package(resource_path)
    result.imported_catalogs.add(_keyword_key(label))
    if direct:
        result.resource_imports.setdefault(label, {})[os.path.basename(resource_path)] = [
            str(library.get("name", "")) for library in parsed["libraries"]
            if not _is_python_library(library.get("name", ""))
        ]
    if already_visited:
        return
    for name in parsed["keywords"]:
        result.keyword_catalog.setdefault(_kw_lookup(name), []).append((label, name))
        _record_keyword_source(result, label, name, resource_path)
    for library in parsed["libraries"]:
        name = str(library.get("name", ""))
        if _is_python_library(name):
            continue
        result.imported_catalogs.add(_keyword_key(name))
        _register_library_catalog(result, name)
    for resource in parsed["resources"]:
        nested = _resolve_resource_path(resource.get("name"), resource_path)
        if nested:
            _register_resource_catalog(result, nested, visited, direct=False)


def _discover_available_catalogs(result, usages):
    unresolved = {item.get("name") for item in usages if item.get("name") and not _catalog_matches(result, item.get("name"))}
    if not unresolved or LibraryDocBuilder is None:
        return
    try:
        import robot.libraries
        standard = [module.name for module in pkgutil.iter_modules(robot.libraries.__path__)]
    except Exception:
        standard = []
    external = [module.name for module in pkgutil.iter_modules()
                if module.name.casefold().endswith("library")]
    for library in sorted(set(standard + external)):
        _register_library_catalog(result, library)
        unresolved = {name for name in unresolved if not _catalog_matches(result, name)}
        if not unresolved:
            break


def _append_used_technical_keywords(result, usages, library_filter=None):
    used_by_library = {}
    for usage in usages:
        if usage.get("type") == "user" or not usage.get("name"):
            continue
        matches = _catalog_matches(result, usage["name"])
        # Prefer catalogs actually imported by the project over libraries found by discovery.
        imported = [match for match in matches if _keyword_key(match[0]) in result.imported_catalogs]
        matches = imported or matches[:1]
        for library, keyword_name in matches:
            usage_library = usage.get("library")
            if usage_library and _keyword_key(usage_library) != _keyword_key(library):
                continue
            if not _matches_library_filter(library, library_filter):
                continue
            used_by_library.setdefault(library, {})[_keyword_key(keyword_name)] = keyword_name

    for library, used_keywords in used_by_library.items():
        label = _library_label(library)
        _add_keyword_group(result, label, used_keywords.values())
        values = [item["name"] for item in result.keyword_groups[label]]
        groups = {}
        for name in values:
            source = result.keyword_sources.get(f"{_keyword_key(library)}::{_kw_lookup(name)}", "")
            groups.setdefault(source, []).append(name)
        for resource in result.resource_imports.get(label, {}):
            groups.setdefault(resource, [])
        groups = dict(sorted(groups.items())) if any(groups) else {}
        _upsert_technical_item(result, label, library, values, groups)

    # Imported resource packages are traced even when none of their own keywords is called directly.
    for package, resources in result.resource_imports.items():
        if package in used_by_library or not _matches_library_filter(package, library_filter):
            continue
        _upsert_technical_item(result, package, package, [], {resource: [] for resource in sorted(resources)})


def _upsert_technical_item(result, label, library, values, groups):
    existing = next(
        (item for item in result.files
         if item.get("type") == "keywords"
         and item.get("keyword_type") == "technical"
         and item.get("library") == label),
        None,
    )
    resource_libraries = result.resource_imports.get(label, {})
    if existing is None:
        result.files.append({"type": "keywords", "keyword_type": "technical", "library": label, "file": library,
                             "values": values, "groups": groups, "resource_libraries": resource_libraries})
        result.summary["technical_keywords"] += len(values)
    else:
        existing["values"] = values
        existing["groups"] = groups
        existing["resource_libraries"] = resource_libraries


class RobotScanner:
    def __init__(self, keyword_mode="user", library_filter=None, collect_project=True, discover_catalogs=True):
        if keyword_mode not in ("user", "technical", "both"):
            raise ValueError("keyword_mode must be user, technical or both")
        self.keyword_mode = keyword_mode
        self.library_filter = _keyword_key(library_filter) if library_filter else None
        self.collect_project = collect_project
        # Discovery loads every installed library to resolve unknown calls, which is slow.
        self.discover_catalogs = discover_catalogs

    def _technical_keywords(self, library):
        if LibraryDocBuilder is None:
            return []
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                return LibraryDocBuilder().build(library).keywords
        except Exception:
            return []

    def scan(self, path, result):
        technical_usages = []
        project_keyword_usages = []
        project_keyword_names = []
        external_resources = []
        scan_root = os.path.abspath(os.path.dirname(path) if os.path.isfile(path) else path)
        for file in _iter_robot_files(path):
            parsed = _parse_robot_file(file)
            project_keyword_names.extend(parsed["keywords"])

            for resource in parsed["resources"]:
                resolved = _resolve_resource_path(resource.get("name"), file)
                if resolved and not _is_within(resolved, scan_root):
                    external_resources.append(resolved)

            if parsed["tests"] and self.collect_project:
                data_driver_path = (
                    _resolve_resource_path(parsed["data_driver_file"], file)
                    if parsed["data_driver_file"] else None
                )
                data_driver_rows = (
                    _excel_data_row_count(data_driver_path, parsed["data_driver_sheet"])
                    if data_driver_path else None
                )
                suite_types = []
                if parsed["has_gherkin"]:
                    suite_types.append("bdd")
                if parsed["has_template"] or parsed["data_driver_imported"]:
                    suite_types.append("ddt")
                if not suite_types:
                    suite_types.append("generic")
                test_count = len(parsed["tests"])
                if parsed["data_driver_imported"] and data_driver_rows is not None:
                    test_count = data_driver_rows
                driver_file_name = (
                    os.path.basename(data_driver_path)
                    if data_driver_path else os.path.basename(
                        str(parsed["data_driver_file"])
                        .replace("${CURDIR}", "")
                        .replace("${/}", "/")
                        .replace("\\", "/")
                    )
                    if parsed["data_driver_file"] else None
                )
                result.files.append({
                    "type": "suite",
                    "name": _suite_name(file),
                    "tests": parsed["tests"],
                    "test_template": parsed["test_template"],
                    "test_count": test_count,
                    "suite_type": suite_types[0],
                    "suite_types": suite_types,
                    "data_driver_file": driver_file_name,
                    "data_driver_path": data_driver_path,
                    "data_driver_rows": data_driver_rows,
                    "data_driver_file_found": data_driver_path is not None,
                    "file": file,
                })
                result.summary["suites"] += 1
                result.summary["tests"] += test_count

            if parsed["keywords"] and self.collect_project and self.keyword_mode in ("user", "both"):
                result.files.append({"type": "keywords", "keyword_type": "user", "file": file, "values": parsed["keywords"]})
                result.summary["keywords"] += len(parsed["keywords"])

            for call in parsed["calls"]:
                usage = {"type": "keyword_usage", "file": file, "resolved_type": "user" if call["name"] in parsed["keywords"] else "technical", **call}
                project_keyword_usages.append(usage)
                if self.collect_project:
                    result.files.append(usage)
                else:
                    technical_usages.append(usage)

            for library in parsed["libraries"]:
                key = _normalized_setting_identity(library.get("name"), "library")
                if self.collect_project:
                    _record_setting_usage(result.settings_usage["libraries"], key, file)
                if key not in result.libraries_set:
                    result.libraries_set.add(key)
                    result.libraries.append(library)

            for resource in parsed["resources"]:
                resource = dict(resource)
                resource["name"] = _resource_display_name(resource.get("name"), file, scan_root)
                key = _normalized_setting_identity(resource.get("name"), "resource")
                if self.collect_project:
                    _record_setting_usage(result.settings_usage["resources"], key, file)
                if key not in result.resources_set:
                    result.resources_set.add(key)
                    result.resources.append(resource)

            for tag, count in parsed["tags"].items():
                if self.collect_project:
                    result.tags[tag] = result.tags.get(tag, 0) + count
            if self.collect_project:
                for test, tags in parsed["test_tags"].items():
                    for tag in tags:
                        tagged_tests = result.tag_tests.setdefault(tag, [])
                        entry = {"file": file, "test": test}
                        if entry not in tagged_tests:
                            tagged_tests.append(entry)
                if parsed["data_driver_imported"] and parsed["test_template"]:
                    template_key = _keyword_key(parsed["test_template"])
                    template_tags = next(
                        (tags for name, tags in parsed["keyword_tags"].items() if _keyword_key(name) == template_key),
                        [],
                    )
                    for test in parsed["tests"]:
                        for tag in template_tags:
                            tagged_tests = result.tag_tests.setdefault(tag, [])
                            entry = {"file": file, "test": test}
                            if entry not in tagged_tests:
                                tagged_tests.append(entry)

        for usage in project_keyword_usages:
            matched_keyword = _resolve_user_keyword_call(usage["name"], project_keyword_names)
            if matched_keyword:
                usage["name"] = matched_keyword
                usage["resolved_type"] = "user"

        if self.keyword_mode in ("technical", "both"):
            result.technical_scanned = True
            result.imported_catalogs.add(_keyword_key("BuiltIn"))
            if not self.library_filter or self.library_filter in ("builtin", "built in"):
                _register_library_catalog(result, "BuiltIn")
            visited_resources = set()
            for resolved in external_resources:
                _register_resource_catalog(result, resolved, visited_resources)
            for library in result.libraries:
                name = str(library.get("name", ""))
                if _is_python_library(name):
                    continue
                result.imported_catalogs.add(_keyword_key(name))
                if not _matches_library_filter(name, self.library_filter):
                    continue
                _register_library_catalog(result, name)
            if self.discover_catalogs:
                source_usages = technical_usages if not self.collect_project else [item for item in result.files
                    if item.get("type") == "keyword_usage"
                    and item.get("resolved_type") == "technical"]
                _discover_available_catalogs(result, source_usages)
            else:
                source_usages = [item for item in project_keyword_usages if item.get("resolved_type") == "technical"]
            _append_used_technical_keywords(
                result,
                source_usages,
                self.library_filter,
            )


class MarkdownScanner:
    def scan(self, path, result):
        for file in iter_files(path):
            if not file.lower().endswith(".md"):
                continue
            try:
                text = Path(file).read_text(encoding="utf-8")
            except OSError:
                continue
            is_robot_markdown = file.lower().endswith(".robot.md")
            source_lines = text.splitlines()
            if is_robot_markdown:
                robot_lines = []
                in_robot_block = False
                for raw_line in source_lines:
                    fence = raw_line.strip().lower()
                    if fence.startswith("```"):
                        language = fence[3:].strip()
                        if not in_robot_block and language in ("robot", "robotframework"):
                            in_robot_block = True
                            continue
                        if in_robot_block:
                            in_robot_block = False
                            continue
                    if in_robot_block:
                        robot_lines.append(raw_line)
                source_lines = robot_lines

            tests = []
            keywords = []
            variables = []
            in_tests = False
            section = None
            current_keyword = None
            for raw_line in source_lines:
                stripped = raw_line.strip()
                if stripped.lower().startswith("*** test cases"):
                    section = "test cases"
                    in_tests = True
                    continue
                if in_tests and stripped.startswith("***"):
                    in_tests = False
                if stripped.lower().startswith("*** keywords"):
                    section = "keywords"
                    continue
                if stripped.lower().startswith("*** variables"):
                    section = "variables"
                    continue
                if not stripped or stripped.startswith("#"):
                    continue
                cells = _split_cells(raw_line)
                if not cells:
                    continue
                first = cells[0]
                if section == "test cases" and not raw_line[:1].isspace() and not first.startswith("["):
                    tests.append(first)
                elif section == "keywords":
                    if raw_line[:1].isspace() or first.startswith("["):
                        continue
                    keywords.append(first)
                    current_keyword = first
                elif section == "variables":
                    _add_variable_cells(variables, cells)
            if tests:
                result.files.append({"type": "suite", "source_type": "robot-markdown" if is_robot_markdown else "markdown", "name": _suite_name(file), "tests": tests, "file": file})
                result.summary["suites"] += 1
                result.summary["tests"] += len(tests)
            if keywords:
                result.files.append({"type": "keywords", "keyword_type": "user", "source_type": "robot-markdown", "file": file, "values": keywords})
                result.summary["keywords"] += len(keywords)
            if variables:
                variables = [_format_variable(name, values) for name, values in variables]
                result.files.append({"type": "variables", "source_type": "robot-markdown", "file": file, "values": variables})
                result.summary["variables"] += len(variables)


class ExecutionScanner:
    def scan(self, path, result):
        artifact_names = {"log.html": "log", "report.html": "report", "output.xml": "output"}
        known_artifacts = {item.get("path") for item in result.artifacts}
        for file in iter_files(path):
            artifact_type = artifact_names.get(os.path.basename(file).lower())
            if artifact_type and file not in known_artifacts:
                result.artifacts.append({"type": artifact_type, "path": file})
                known_artifacts.add(file)

        declared = {value for item in result.files if item.get("type") == "keywords" and item.get("keyword_type") == "user" for value in item.get("values", [])}
        seen_tests = {(item.get("suite", ""), item.get("test", "")) for item in result.executions}
        for file in iter_files(path):
            if os.path.basename(file).lower() != "output.xml":
                continue
            try:
                root = ET.parse(file).getroot()
            except (OSError, ET.ParseError):
                continue
            result.execution_runs.append({"file": file, "generated": root.get("generated", "")})
            for suite in root.iter("suite"):
                suite_name = suite.findtext("name", "")
                for test in suite.findall("test"):
                    test_key = (suite_name, test.get("name", ""))
                    if test_key in seen_tests:
                        continue
                    seen_tests.add(test_key)
                    keywords = []
                    for keyword in test.findall(".//kw"):
                        name = keyword.get("name")
                        if name:
                            library = keyword.get("library")
                            keywords.append({"name": name, "library": library, "type": "user" if name in declared else "technical"})
                    status = test.find("status")
                    execution = {"type": "execution", "file": file, "suite": suite_name, "test": test.get("name", ""), "status": status.get("status") if status is not None else "UNKNOWN", "keywords": keywords}
                    result.executions.append(execution)
                    result.files.append(execution)
        result.summary["executed_tests"] = len(result.executions)


class VariableScanner:
    def scan(self, path, result):
        for file in _iter_robot_files(path):
            parsed = _parse_robot_file(file)
            if not parsed["variables"]:
                continue
            result.files.append({"type": "variables", "file": file, "values": parsed["variables"]})
            result.summary["variables"] += len(parsed["variables"])

        for file in iter_files(path):
            if not file.endswith((".yml", ".yaml")):
                continue
            if os.path.basename(file).startswith("."):
                continue
            variables = _parse_yaml_variable_file(file)
            if not variables:
                continue
            result.files.append({"type": "variables", "file": file, "values": variables})
            result.summary["variables"] += len(variables)
