'use strict';

// Runs inside the webview (serialized with toString); it must not use closures from this module.
function createInventory(vscode, dom, versionOf) {
    const SECTIONS = [
        { id: 'libraries', title: 'Libraries', icon: 'library', kind: 'library', count: 'libraries' },
        { id: 'resources', title: 'Resources', icon: 'resource', kind: 'resource', count: 'resources' },
        { id: 'suites', title: 'Suites / Tests', icon: 'suite', kind: 'suite', count: 'tests', tile: 'Tests' },
        { id: 'keywords', title: 'User Keywords', icon: 'keyword', kind: 'user', count: 'keywords' },
        { id: 'technical', title: 'Standards / 3rd Parties', icon: 'technical', kind: 'technical', count: 'technical' },
        { id: 'variables', title: 'Variables', icon: 'variable', kind: 'variable', count: 'variables' },
        { id: 'tags', title: 'Tags', icon: 'tag', kind: 'tag', count: 'tags' },
        { id: 'executions', title: 'Execution', icon: 'play', kind: 'execution', count: 'executions', tile: 'Executions',
            empty: 'No Robot Framework run found. Run your tests to produce log.html, report.html and output.xml.' },
    ];
    const { get, el, iconEl, pill, fileName } = dom;
    const LIMIT = 120;
    const searchable = new WeakMap();
    const expanded = new Set();
    let data, status = '', loading = false, current = 'all';

    function link(label, target, className) {
        if (!target || !(target.path || target.site)) return el('span', className || 'name', label);
        const button = el('button', 'link ' + (className || 'name'), label);
        button.type = 'button';
        button.title = target.site ? 'Go to definition' : 'Open ' + fileName(target.path) + (target.line ? ':' + target.line : '');
        button.addEventListener('click', event => {
            event.preventDefault();
            event.stopPropagation();
            vscode.postMessage({
                type: 'open', path: target.path, line: target.line, site: target.site, version: versionOf(),
            });
        });
        return button;
    }

    function text(item) {
        let value = searchable.get(item);
        if (value === undefined) {
            const parts = [];
            const walk = node => {
                if (typeof node === 'string') parts.push(node);
                else if (Array.isArray(node)) node.forEach(walk);
                else if (node && typeof node === 'object') {
                    ['name', 'path', 'library', 'value', 'args', 'files', 'tags', 'tests', 'calls', 'keywords', 'variables'].forEach(key => walk(node[key]));
                }
            };
            walk(item);
            value = parts.join(' ').toLowerCase();
            searchable.set(item, value);
        }
        return value;
    }

    function details(summary, build) {
        const node = el('details', 'item');
        const head = el('summary');
        head.append(iconEl('chevron', 'chevron'), ...summary);
        node.append(head);
        let built = false;
        node.addEventListener('toggle', () => {
            if (node.open && !built) {
                built = true;
                node.append(build());
            }
        });
        return node;
    }

    function callList(calls) {
        if (!calls.length) return el('p', 'empty sub', 'No keyword calls');
        const list = el('ul', 'calls sub');
        for (const call of calls) {
            const item = el('li', 'call ' + call.kind);
            item.append(iconEl('calls'), link(call.name, call));
            if (call.count > 1) item.append(pill('\u00d7' + call.count));
            item.append(pill(call.kind === 'user' ? 'Project' : call.kind === 'technical' ? 'Library' : 'Unresolved', 'kind-' + call.kind));
            list.append(item);
        }
        return list;
    }

    function setting(entry) {
        const row = el('div', 'row');
        row.append(link(entry.name, entry));
        if (entry.args && entry.args.length) row.append(el('span', 'path', entry.args.join(', ')));
        const imported = pill('Imported \u00d7' + entry.count);
        // The files that import it are listed when pointing at the count, as in the web report.
        const files = entry.files || [];
        if (files.length) {
            imported.title = 'Imported in ' + files.length + (files.length === 1 ? ' file' : ' files') + ':\n' +
                files.slice(0, 30).join('\n') + (files.length > 30 ? '\n\u2026 and ' + (files.length - 30) + ' more' : '');
            imported.classList.add('has-tip');
        }
        row.append(imported);
        if (entry.package) {
            const packaged = pill('Package ' + entry.package, 'kind-technical');
            packaged.title = 'Resource file shipped by the installed Python package ' + entry.package;
            row.append(packaged);
        } else if (entry.external) {
            row.append(pill('Library source', 'kind-technical'));
        }
        return row;
    }

    function suite(entry) {
        return details([
            iconEl('suite'), link(entry.name, { path: entry.path, line: 1 }), el('span', 'path', entry.path),
            pill(entry.type.toUpperCase()), pill(entry.tests.length + (entry.tests.length === 1 ? ' test' : ' tests')),
        ], () => {
            const list = el('div', 'sub');
            if (!entry.tests.length) list.append(el('p', 'empty', 'No tests'));
            for (const test of entry.tests) {
                const summary = [iconEl('test'), link(test.name, { path: entry.path, line: test.line })];
                test.tags.forEach(tag => summary.push(pill(tag, 'kind-tag')));
                summary.push(pill(test.calls.length + (test.calls.length === 1 ? ' keyword call' : ' keyword calls')));
                list.append(details(summary, () => callList(test.calls)));
            }
            return list;
        });
    }

    function keyword(entry) {
        return details([
            iconEl('keyword'), link(entry.name, entry), el('span', 'path', entry.path),
            pill(entry.uses ? 'Used \u00d7' + entry.uses : 'Unused', entry.uses ? '' : 'kind-unresolved'),
            pill(entry.calls.length + (entry.calls.length === 1 ? ' keyword call' : ' keyword calls')),
        ], () => callList(entry.calls));
    }

    function group(entry) {
        return details([
            iconEl('technical'), link(entry.library, entry),
            entry.external ? pill('Library source', 'kind-technical') : pill('Resource package'),
            pill(entry.keywords.length + (entry.keywords.length === 1 ? ' keyword' : ' keywords')),
        ], () => {
            const list = el('ul', 'calls sub');
            for (const item of entry.keywords) {
                const row = el('li', 'call technical');
                row.append(iconEl('calls'), link(item.name, item), pill(item.uses ? 'Used \u00d7' + item.uses : 'Not called'));
                list.append(row);
            }
            return list;
        });
    }

    // Variables are listed by the file that defines them; opening a file shows its data.
    const grouped = new WeakMap();

    function variableFiles() {
        let files = grouped.get(data);
        if (!files) {
            const byPath = new Map();
            for (const entry of data.variables) {
                if (!byPath.has(entry.path)) byPath.set(entry.path, { name: fileName(entry.path), path: entry.path, variables: [] });
                byPath.get(entry.path).variables.push(entry);
            }
            files = [...byPath.values()];
            grouped.set(data, files);
        }
        return files;
    }

    function variableFile(group) {
        const count = group.variables.length;
        const summary = [iconEl('variable'), link(group.name, { path: group.path, line: 1 })];
        if (group.path !== group.name) summary.push(el('span', 'path', group.path));
        summary.push(pill(count + (count === 1 ? ' variable' : ' variables')));
        return details(summary, () => {
            const list = el('div', 'sub');
            for (const entry of group.variables) {
                const row = el('div', 'row');
                row.append(link(entry.name, entry));
                if (entry.value) row.append(el('span', 'path value', entry.value));
                list.append(row);
            }
            return list;
        });
    }

    function tag(entry) {
        return details([iconEl('tag'), el('span', 'name', entry.name), pill(entry.count + (entry.count === 1 ? ' test' : ' tests'))], () => {
            const list = el('ul', 'calls sub');
            for (const test of entry.tests) {
                const row = el('li', 'call');
                row.append(iconEl('test'), link(test.name, test), el('span', 'path', test.path));
                list.append(row);
            }
            return list;
        });
    }

    // Run artifacts are listed by the folder that holds them; logs and reports preview inside VS Code.
    function executionFolders() {
        let folders = grouped.get(data.executions);
        if (!folders) {
            const byFolder = new Map();
            for (const artifact of data.executions.artifacts) {
                const cut = artifact.path.lastIndexOf('/');
                const folder = cut < 0 ? '.' : artifact.path.slice(0, cut);
                if (!byFolder.has(folder)) byFolder.set(folder, { name: folder === '.' ? 'Project root' : fileName(folder), path: folder, files: [] });
                byFolder.get(folder).files.push({ name: fileName(artifact.path), path: artifact.path, type: artifact.type });
            }
            folders = [...byFolder.values()];
            grouped.set(data.executions, folders);
        }
        return folders;
    }

    function executionFolder(entry) {
        return details([
            iconEl('folder'), el('span', 'name', entry.name), entry.path !== entry.name ? el('span', 'path', entry.path) : '',
            pill(entry.files.length + (entry.files.length === 1 ? ' file' : ' files')),
        ].filter(Boolean), () => {
            const list = el('div', 'sub');
            for (const file of entry.files) {
                const row = el('div', 'row');
                if (file.type === 'log' || file.type === 'report') {
                    const preview = el('button', 'link name', file.name);
                    preview.type = 'button';
                    preview.title = 'Preview this ' + file.type + ' in VS Code';
                    preview.addEventListener('click', () => vscode.postMessage({ type: 'previewArtifact', path: file.path, version: versionOf() }));
                    row.append(iconEl(file.type === 'log' ? 'suite' : 'findings'), preview, pill(file.type === 'log' ? 'Log' : 'Report', 'kind-technical'));
                } else {
                    row.append(iconEl('code'), link(file.name, { path: file.path, line: 1 }), pill('output.xml'));
                }
                list.append(row);
            }
            return list;
        });
    }

    function executionStats() {
        const run = data.executions;
        const stats = el('div', 'exec-stats');
        stats.append(pill(run.total + ' total'), pill(run.pass + ' pass', 'exec-pass'), pill(run.fail + ' fail', 'exec-fail'),
            pill(run.skip + ' skip', 'exec-skip'));
        if (run.last_run) stats.append(el('span', 'path', 'Last run ' + run.last_run.replace('T', ' ').slice(0, 19)));
        return stats;
    }

    const RENDERERS = {
        libraries: setting, resources: setting, suites: suite, keywords: keyword,
        technical: group, variables: variableFile, tags: tag, executions: executionFolder,
    };

    function tiles() {
        const bar = el('div', 'kpis');
        bar.setAttribute('role', 'group');
        bar.setAttribute('aria-label', 'Inventory sections');
        for (const def of SECTIONS) {
            const button = el('button', 'kpi ' + def.kind);
            button.type = 'button';
            button.setAttribute('aria-pressed', String(current === def.id));
            const label = el('span', 'kpi-text');
            label.append(el('span', 'kpi-value', String(data.summary[def.count])), el('span', 'kpi-label', def.tile || def.title));
            button.append(iconEl(def.icon, 'kind-icon'), label);
            button.addEventListener('click', () => {
                current = current === def.id ? 'all' : def.id;
                render();
            });
            bar.append(button);
        }
        return bar;
    }

    function section(def, items, filtered) {
        const card = el('section', 'group ' + def.kind);
        const heading = el('h3');
        heading.append(iconEl(def.icon, 'kind-icon'), def.title, el('span', 'count', String(items.length)));
        const body = el('div', 'group-body');
        card.append(heading, body);
        if (def.id === 'executions' && (data.executions.total || data.executions.runs)) body.append(executionStats());
        if (!items.length) {
            body.append(el('p', 'empty', filtered ? 'No matches' : def.empty || 'Not found'));
            return card;
        }
        const showAll = expanded.has(def.id);
        for (const item of showAll ? items : items.slice(0, LIMIT)) body.append(RENDERERS[def.id](item));
        if (!showAll && items.length > LIMIT) {
            const more = el('button', 'action show-more', 'Show all ' + items.length);
            more.type = 'button';
            more.addEventListener('click', () => {
                expanded.add(def.id);
                render();
            });
            body.append(more);
        }
        return card;
    }

    function render() {
        const root = get('inventory-body');
        if (!data) {
            if (loading) {
                // The scan is running: a spinning notice takes the place of the plain status text.
                const notice = el('div', 'notice');
                notice.setAttribute('role', 'status');
                notice.append(iconEl('refresh', 'ico spin'), el('span', '', status));
                root.replaceChildren(notice);
                return;
            }
            root.replaceChildren(el('p', 'empty', status || 'Run an audit to explore the workspace.'));
            return;
        }
        const filter = get('inventory-search').value.trim().toLowerCase();
        const cards = SECTIONS.filter(def => current === 'all' || current === def.id).map(def => {
            const items = def.id === 'variables' ? variableFiles() : def.id === 'executions' ? executionFolders() : data[def.id];
            return section(def, filter ? items.filter(item => text(item).includes(filter)) : items, Boolean(filter));
        });
        root.replaceChildren(tiles(), ...cards);
    }

    get('inventory-search').addEventListener('input', render);
    return {
        set(next, message, scanning) {
            loading = Boolean(scanning);
            if (next) {
                next.executions = next.executions || { total: 0, pass: 0, fail: 0, skip: 0, runs: 0, last_run: '', artifacts: [] };
                next.summary.executions = next.summary.executions || 0;
            }
            data = next;
            status = message || '';
            render();
        },
    };
}

module.exports = { createInventory };
