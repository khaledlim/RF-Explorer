import json
import os

from .html import _relative_path


def _relative_paths(value, root):
    if isinstance(value, dict):
        return {
            key: _relative_path(item, root) if key in ("file", "path") and isinstance(item, str) and os.path.isabs(item)
            else _relative_paths(item, root)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_relative_paths(item, root) for item in value]
    return value


def export_json(result, path, scanned_path=None):

    data = result.__dict__.copy()
    data.pop('libraries_set', None)
    data.pop('resources_set', None)
    data.pop('settings_usage', None)
    data.pop('library_catalog_loaded', None)
    data.pop('imported_catalogs', None)
    data.pop('keyword_sources', None)
    if 'libraries' in data:
        data['libraries'] = list(data['libraries'])
    if 'resources' in data:
        data['resources'] = list(data['resources'])

    ordered = {}
 
    for k in ['libraries', 'resources', 'tags']:
        if k in data:
            ordered[k] = data[k]
    for k in data:
        if k not in ordered and k != 'summary':
            ordered[k] = data[k]

    summary = data.get('summary', {})
    summary_ordered = {}
    summary_ordered['libraries'] = len(data.get('libraries', []))
    summary_ordered['resources'] = len(data.get('resources', []))
    tags = data.get('tags', {})
    summary_ordered['tags'] = len(tags) if tags else 0
    for k in summary:
        if k not in summary_ordered:
            summary_ordered[k] = summary[k]
    ordered['summary'] = summary_ordered

    if 'summary' in ordered:
        summary_value = ordered.pop('summary')
        ordered['summary'] = summary_value

    if scanned_path:
        root = os.path.abspath(scanned_path if os.path.isdir(scanned_path) else os.path.dirname(scanned_path))
        ordered = _relative_paths(ordered, root)

    with open(path, "w", encoding="utf-8") as f:
        json.dump(ordered, f, indent=2, ensure_ascii=False)
