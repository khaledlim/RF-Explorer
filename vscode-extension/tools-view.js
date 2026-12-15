'use strict';

// Runs inside the webview (serialized with toString); it must not use closures from this module.
function createTools(vscode, dom, versionOf, workspaceKeywords) {
    const { get, el, iconEl, pill, button, fileName } = dom;
    const state = {
        environment: { state: 'idle' },
        libraries: { selected: '', filter: '', details: {} },
        search: { state: 'idle', pattern: '' },
        sbom: { state: 'idle', vulnerabilities: true, library: '' },
        interpreters: { state: 'idle', list: [], selected: '', error: '' },
    };
    const expanded = new Set();
    const send = message => vscode.postMessage(message);
    const LIMIT = 150;

    function html(markup) {
        const template = document.createElement('template');
        template.innerHTML = markup || '';
        // Libdoc marks references to sections and keywords with backticks: show them as code.
        const walker = document.createTreeWalker(template.content, NodeFilter.SHOW_TEXT);
        const texts = [];
        while (walker.nextNode()) texts.push(walker.currentNode);
        for (const node of texts) {
            if (!node.nodeValue.includes('`') || node.parentElement && node.parentElement.closest('pre, code, a')) continue;
            const parts = node.nodeValue.split(/`([^`\n]+)`/);
            if (parts.length < 3) continue;
            const fragment = document.createDocumentFragment();
            parts.forEach((part, index) => fragment.append(index % 2 ? el('code', '', part) : document.createTextNode(part)));
            node.replaceWith(fragment);
        }
        return template.content;
    }

    function header(title, copy, actions) {
        const bar = el('div', 'toolbar');
        const text = el('div');
        text.append(el('h2', '', title), el('p', 'section-copy', copy));
        const box = el('div', 'actions');
        box.append(...actions);
        bar.append(text, box);
        return bar;
    }

    function loading(text, kind) {
        const box = el('div', 'notice');
        box.setAttribute('role', 'status');
        const spin = iconEl('refresh', 'ico spin');
        box.append(spin, el('span', '', text), button('Cancel', () => send({ type: 'cancel', kind })));
        return box;
    }

    function failure(error, retry) {
        const box = el('div', 'notice error');
        box.setAttribute('role', 'alert');
        box.append(iconEl('alert'), el('span', '', error || 'The task failed.'));
        if (retry) box.append(button('Retry', retry));
        return box;
    }

    // A text field with a button that empties it, like the search fields of the web application.
    function clearable(input, onClear) {
        const wrap = el('span', 'clearable');
        const clear = el('button', 'clear-button');
        clear.type = 'button';
        clear.title = 'Clear';
        clear.setAttribute('aria-label', 'Clear');
        clear.append(iconEl('close'));
        const sync = () => { clear.hidden = !input.value; };
        input.addEventListener('input', sync);
        clear.addEventListener('click', () => {
            input.value = '';
            sync();
            input.dispatchEvent(new Event('input', { bubbles: true }));
            if (onClear) onClear();
            input.focus();
        });
        // Typing is not the only way to fill the field (a library can be chosen from the list).
        input.addEventListener('change', sync);
        wrap.append(input, clear);
        sync();
        wrap.sync = sync;
        return wrap;
    }

    function search(placeholder, value, onInput) {
        const label = el('label', 'search');
        const input = el('input');
        input.type = 'search';
        input.placeholder = placeholder;
        input.value = value || '';
        input.setAttribute('aria-label', placeholder);
        input.addEventListener('input', () => onInput(input.value));
        label.append(iconEl('search'), input);
        return label;
    }

    function card(kind, icon, title, count) {
        const section = el('section', 'group ' + kind);
        const heading = el('h3');
        heading.append(iconEl(icon, 'kind-icon'), title);
        if (count !== undefined) heading.append(el('span', 'count', String(count)));
        const body = el('div', 'group-body');
        section.append(heading, body);
        return { section, body };
    }

    // A card whose title folds and unfolds its content.
    function foldable(kind, icon, title, count, open) {
        const section = el('details', 'group foldable ' + kind);
        section.open = Boolean(open);
        const summary = el('summary');
        summary.append(iconEl('chevron', 'chevron'), iconEl(icon, 'kind-icon'), el('strong', 'fold-title', title));
        if (count !== undefined) summary.append(el('span', 'count', String(count)));
        const body = el('div', 'group-body');
        section.append(summary, body);
        return { section, body };
    }

    function tile(icon, kind, value, label) {
        const box = el('div', 'kpi static ' + kind);
        const text = el('span', 'kpi-text');
        text.append(el('span', 'kpi-value', String(value)), el('span', 'kpi-label', label));
        box.append(iconEl(icon, 'kind-icon'), text);
        return box;
    }

    // ----- Python interpreter (shared by Environment, Libraries, Keyword search and SBOM) -----
    const bars = [];
    const ENTER_PATH = '::enter-interpreter-path::';

    function interpreterLabel(item) {
        const robot = item.robot_version ? ' \u00b7 Robot ' + item.robot_version : ' \u00b7 no Robot';
        return interpreterName(item) + ' \u2014 Python ' + item.python_version + robot + ' (' + item.kind + ')';
    }

    // A generic folder name such as .venv says nothing: the folder that holds it names the environment.
    function interpreterName(item) {
        if (!['.venv', 'venv', 'env', '.env'].includes(item.name.toLowerCase()) || item.kind === 'server') return item.name;
        const parts = String(item.path).split(String.fromCharCode(92)).join('/').split('/');
        const at = parts.lastIndexOf(item.name);
        return at > 0 ? parts[at - 1] + ' / ' + item.name : item.name;
    }

    function syncBars() {
        const current = state.interpreters;
        const busy = current.state === 'loading';
        const items = current.list.map(item => ({ value: item.server ? '' : item.path, text: interpreterLabel(item), title: item.path }));
        if (!items.some(item => item.value === '')) items.unshift({ value: '', text: 'Default \u2014 the interpreter of RF Explorer', title: '' });
        if (!items.some(item => item.value === current.selected)) items.push({ value: current.selected, text: current.selected, title: current.selected });
        const option = (item) => {
            const node = el('option', '', item.text);
            node.value = item.value;
            node.title = item.title;
            return node;
        };
        for (const bar of bars) {
            const detected = el('optgroup');
            detected.label = 'Detected interpreters';
            detected.append(...items.map(option));
            const other = el('optgroup');
            other.label = 'Other';
            other.append(option({ value: ENTER_PATH, text: 'Enter interpreter path\u2026', title: 'Type the path of a virtual environment or a Python executable' }));
            bar.select.replaceChildren(detected, other);
            bar.select.value = current.selected;
            bar.select.title = bar.select.selectedOptions[0] ? bar.select.selectedOptions[0].title : '';
            for (const control of [bar.select, bar.refresh]) control.disabled = busy;
            bar.status.textContent = busy ? 'Detecting interpreters\u2026' : current.state === 'error' ? current.error : '';
            bar.status.className = 'interpreter-status' + (current.state === 'error' ? ' error' : '');
        }
    }

    function interpreterBar() {
        for (let index = bars.length - 1; index >= 0; index--) if (!bars[index].box.isConnected) bars.splice(index, 1);
        const box = el('div', 'interpreter-bar');
        const select = el('select');
        select.setAttribute('aria-label', 'Python interpreter');
        select.addEventListener('change', () => {
            if (select.value === ENTER_PATH) {
                syncBars();
                send({ type: 'enterInterpreter' });
            } else {
                send({ type: 'selectInterpreter', path: select.value });
            }
        });
        const refresh = el('button', 'icon-button bordered');
        refresh.type = 'button';
        refresh.title = 'Refresh interpreters and environment';
        refresh.setAttribute('aria-label', 'Refresh interpreters and environment');
        refresh.append(iconEl('refresh'));
        refresh.addEventListener('click', () => {
            state.interpreters.state = 'loading';
            syncBars();
            send({ type: 'interpreters', refresh: true });
            loadEnvironment(true);
        });
        const status = el('span', 'interpreter-status');
        status.setAttribute('role', 'status');
        const label = el('label', 'interpreter-label', 'Python interpreter');
        label.append(select);
        box.append(label, refresh, status);
        bars.push({ box, select, refresh, status });
        syncBars();
        return box;
    }

    function resetForInterpreter() {
        state.environment = { state: 'idle' };
        state.libraries = { selected: '', filter: '', details: {} };
        state.search = { state: 'idle', pattern: state.search.pattern };
        state.sbom = { state: 'idle', vulnerabilities: state.sbom.vulnerabilities, library: state.sbom.library };
        if (picker.input) { picker.input.value = ''; if (picker.sync) picker.sync(); }
        renderEnvironment();
        renderLibraryList();
        renderLibraryDetail();
        renderSearch();
        renderSbom();
        loadEnvironment(false);
    }

    // ----- Environment -----
    function loadEnvironment(refresh) {
        state.environment = { state: 'loading', data: state.environment.data };
        renderEnvironment();
        renderLibraryList();
        send({ type: 'environment', refresh: Boolean(refresh) });
    }

    function renderEnvironment() {
        const env = state.environment;
        const nodes = [header('Environment', 'Interpreter and packages inspected by RF Explorer.', [])];
        if (env.state === 'loading') {
            nodes.push(loading('Scanning the Python environment. The first scan can take a minute.', 'environment'));
        } else if (env.state === 'error') {
            nodes.push(failure(env.error, () => loadEnvironment(false)));
        }
        const data = env.data;
        if (data) {
            const tiles = el('div', 'kpis');
            tiles.append(
                tile('server', 'unresolved', data.hostname || '-', 'Host'),
                tile('monitor', 'tag', data.operating_system || '-', 'Operating system'),
                tile('technical', 'technical', data.python_version, 'Python'),
                tile('keyword', 'user', data.robot_version || 'Not installed', 'Robot Framework'),
                tile('resource', 'resource', data.packages.length, 'Packages'),
                tile('library', 'library', data.robot.length + (data.standard_libraries || []).length, 'Robot libraries'));
            nodes.push(tiles);
            const details = card('technical', 'environment', 'Runtime');
            for (const [label, value] of [['Interpreter', data.interpreter], ['Architecture', data.architecture]]) {
                const row = el('div', 'row');
                row.append(el('span', 'path label', label), el('span', 'value', value || '-'));
                details.body.append(row);
            }
            nodes.push(details.section);
            const filter = state.environment.filter || '';
            const packages = card('resource', 'resource', 'Installed packages');
            const list = el('div');
            const renderPackages = () => {
                const query = (state.environment.filter || '').toLowerCase();
                const items = data.packages.filter(item => !query || item.name.toLowerCase().includes(query));
                const shown = expanded.has('packages') ? items : items.slice(0, LIMIT);
                const rows = shown.map(item => {
                    const row = el('div', 'row');
                    const open = el('button', 'link name', item.name);
                    open.type = 'button';
                    open.setAttribute('aria-label', 'Show details for ' + item.name);
                    open.addEventListener('click', () => openPackage(item.name, item.version));
                    row.append(open, pill(item.version));
                    return row;
                });
                if (!items.length) rows.push(el('p', 'empty', 'No matching package'));
                if (shown.length < items.length) {
                    rows.push(button('Show all ' + items.length, () => { expanded.add('packages'); renderPackages(); }));
                }
                packages.section.querySelector('.count').textContent = String(items.length);
                list.replaceChildren(...rows);
            };
            packages.section.querySelector('h3').append(el('span', 'count', ''));
            packages.body.append(search('Filter packages', filter, value => { state.environment.filter = value; renderPackages(); }), list);
            renderPackages();
            nodes.push(packages.section);
        } else if (env.state === 'idle') {
            nodes.push(el('p', 'empty', 'Open this tab to scan the environment.'));
        }
        get('environment-body').replaceChildren(...nodes);
    }

    // ----- Libraries -----
    const libs = {};

    function selectLibrary(name) {
        state.libraries.selected = name;
        if (!state.libraries.details[name] || state.libraries.details[name].state === 'error') {
            state.libraries.details[name] = { state: 'loading' };
            send({ type: 'library', name });
        }
        renderLibraryList();
        renderLibraryDetail();
    }

    // The list opens only while the field has focus, like a combobox.
    const picker = { input: null, list: null, open: false, typed: false, active: -1, names: [] };

    function libraryChoices() {
        const env = state.environment;
        const query = picker.typed ? picker.input.value.trim().toLowerCase() : '';
        const standard = env.data ? env.data.standard_libraries || [] : [];
        const installed = env.data ? env.data.robot.filter(item => !standard.includes(item[0])) : [];
        return [...standard.map(name => [name, null]), ...installed]
            .filter(item => !query || item[0].toLowerCase().includes(query));
    }

    function setActive(index) {
        const options = picker.list.querySelectorAll('[role=option]');
        picker.active = options.length ? Math.max(0, Math.min(index, options.length - 1)) : -1;
        options.forEach((option, position) => option.setAttribute('aria-selected', String(position === picker.active)));
        const current = options[picker.active];
        if (current) {
            picker.input.setAttribute('aria-activedescendant', current.id);
            current.scrollIntoView({ block: 'nearest' });
        } else {
            picker.input.removeAttribute('aria-activedescendant');
        }
    }

    function openPicker(show) {
        picker.open = show;
        picker.list.hidden = !show;
        picker.input.setAttribute('aria-expanded', String(show));
        if (show) renderLibraryList();
    }

    function chooseLibrary(name) {
        picker.input.value = name;
        if (picker.sync) picker.sync();
        picker.typed = false;
        openPicker(false);
        picker.input.blur();
        selectLibrary(name);
    }

    function renderLibraryList() {
        if (!picker.open) return;
        const env = state.environment;
        const nodes = [];
        const choices = libraryChoices();
        const typed = picker.typed ? picker.input.value.trim() : '';
        const option = (name, label, kind) => {
            const row = el('div', 'library-item');
            row.id = 'library-option-' + nodes.length;
            row.setAttribute('role', 'option');
            row.setAttribute('aria-selected', 'false');
            row.append(iconEl(kind || 'library'), el('span', 'name', name), pill(label));
            // Keeping the focus in the field lets the click select before the list closes.
            row.addEventListener('mousedown', event => event.preventDefault());
            row.addEventListener('click', () => chooseLibrary(name));
            nodes.push(row);
        };
        for (const [name, count] of choices) option(name, count === null ? 'Standard' : String(count));
        if (typed && !choices.some(item => item[0].toLowerCase() === typed.toLowerCase())) option(typed, 'Explore', 'search');
        const notes = [];
        if (env.state === 'loading' && !env.data) notes.push('Scanning installed libraries…');
        if (env.state === 'error' && !env.data) notes.push(env.error || 'The environment scan failed.');
        if (!nodes.length && !notes.length) notes.push('No matching library. Press Enter to explore the name.');
        picker.list.replaceChildren(...notes.map(text => el('p', 'empty', text)), ...nodes);
        setActive(nodes.length ? 0 : -1);
    }

    function buildPicker() {
        const box = el('div', 'combo');
        const field = el('label', 'search');
        const input = el('input');
        input.type = 'text';
        input.placeholder = 'Select a library or type a name';
        input.autocomplete = 'off';
        input.setAttribute('role', 'combobox');
        input.setAttribute('aria-label', 'Robot library');
        input.setAttribute('aria-autocomplete', 'list');
        input.setAttribute('aria-expanded', 'false');
        input.setAttribute('aria-controls', 'library-options');
        const wrap = clearable(input);
        picker.sync = wrap.sync;
        field.append(iconEl('library'), wrap);
        const list = el('div', 'combo-list');
        list.id = 'library-options';
        list.setAttribute('role', 'listbox');
        list.hidden = true;
        box.append(field, list);
        Object.assign(picker, { input, list });
        input.addEventListener('focus', () => { picker.typed = false; input.select(); openPicker(true); });
        input.addEventListener('input', () => { picker.typed = true; openPicker(true); });
        input.addEventListener('keydown', event => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                if (!picker.open) openPicker(true);
                else setActive(picker.active + (event.key === 'ArrowDown' ? 1 : -1));
            } else if (event.key === 'Enter') {
                event.preventDefault();
                const active = picker.list.querySelectorAll('[role=option]')[picker.active];
                const name = active ? active.querySelector('.name').textContent : input.value.trim();
                if (name) chooseLibrary(name);
            } else if (event.key === 'Escape' && picker.open) {
                event.stopPropagation();
                openPicker(false);
            }
        });
        input.addEventListener('blur', () => openPicker(false));
        return box;
    }

    // A keyword row: the signature is truncated while collapsed and listed argument by argument when opened.
    function keywordRow(item, { badge, extra, onSource } = {}) {
        const node = el('details', 'item keyword-doc');
        const head = el('summary');
        head.append(iconEl('chevron', 'chevron'));
        const locate = onSource || (item.source ? () => send({ type: 'openSource', path: item.source, line: item.line }) : null);
        if (locate) {
            const goto = el('button', 'icon-button');
            goto.type = 'button';
            goto.title = 'Go to source';
            goto.setAttribute('aria-label', 'Go to source: ' + item.name);
            goto.append(iconEl('code'));
            goto.addEventListener('click', event => {
                // The icon sits inside the summary, so keep the row from toggling.
                event.preventDefault();
                event.stopPropagation();
                locate();
            });
            head.append(goto);
        }
        head.append(el('span', 'name', item.name));
        if (badge) head.append(badge);
        if (item.args.length) {
            const args = el('span', 'args', item.args.join(', '));
            args.title = item.args.join(', ');
            head.append(args);
        }
        node.append(head);
        let built = false;
        node.addEventListener('toggle', () => {
            if (!node.open || built) return;
            built = true;
            const body = el('div', 'sub doc');
            if (item.args.length) {
                const list = el('ul', 'signature');
                list.setAttribute('aria-label', 'Arguments');
                for (const argument of item.args) list.append(el('li', '', argument));
                body.append(list);
            }
            body.append(html(item.doc_html));
            if (extra) body.append(extra());
            node.append(body);
        });
        return node;
    }

    function keywordItem(item) {
        return keywordRow(item);
    }

    function renderLibraryDetail() {
        const name = state.libraries.selected;
        const box = libs.detail;
        const entry = name && state.libraries.details[name];
        if (!name) {
            box.replaceChildren(el('p', 'empty', 'Select a library to read its documentation.'));
            return;
        }
        if (!entry || entry.state === 'loading') {
            box.replaceChildren(loading('Loading ' + name + '…', 'library'));
            return;
        }
        if (entry.state === 'error') {
            box.replaceChildren(failure(entry.error, () => { delete state.libraries.details[name]; selectLibrary(name); }));
            return;
        }
        const data = entry.data;
        const actions = [];
        if (data.libdoc_artifact) {
            actions.push(button('Open libdoc', () => send({ type: 'openLibdoc', name }),
                { icon: 'book', title: 'Open the libdoc page in your browser' }));
        }
        if (data.source) {
            actions.push(button('Go to source', () => send({ type: 'openSource', path: data.source, line: data.line }),
                { icon: 'external' }));
        }
        // The name, version and scope stay in the large header block with the links to the libdoc page and the source.
        const meta = [data.version && 'Version ' + data.version, data.scope && data.scope + ' scope'].filter(Boolean).join(' \u00b7 ');
        const nodes = [header(data.name, meta || 'Robot Framework library', actions)];
        // The library's own documentation is a collapsed section above the keywords: a click opens the text.
        const documentation = foldable('library', 'book', 'Documentation', undefined, false);
        documentation.body.classList.add('doc');
        documentation.body.append(data.doc_html ? html(data.doc_html) : el('p', 'empty', 'This library has no documentation.'));
        nodes.push(documentation.section);
        const list = el('div');
        const renderKeywords = value => {
            const query = value.toLowerCase();
            const items = data.entries.filter(item => !query || item.name.toLowerCase().includes(query));
            list.replaceChildren(...items.map(item => keywordItem(item, data)));
            if (!items.length) list.append(el('p', 'empty', 'No matching keyword'));
        };
        const keywords = foldable('technical', 'keyword', 'Keywords', data.entries.length, false);
        keywords.body.append(search('Filter keywords', '', renderKeywords), list);
        renderKeywords('');
        nodes.push(keywords.section);
        box.replaceChildren(...nodes);
    }

    // ----- Keyword search -----
    const finder = {};

    // Python decides whether the pattern is valid; workspace keywords are matched here with the closest JavaScript regex.
    function workspaceMatcher(pattern) {
        try {
            return new RegExp(pattern.replace(/^\(\?[aiLmsux]+\)/, ''), 'i');
        } catch (error) {
            const lower = pattern.toLowerCase();
            return { test: name => name.toLowerCase().includes(lower) };
        }
    }

    function runSearch(pattern) {
        state.search = { state: 'loading', pattern };
        renderSearch();
        send({ type: 'searchKeywords', pattern });
    }

    function renderSearch() {
        const current = state.search;
        const nodes = [];
        if (current.state === 'loading') {
            nodes.push(loading('Searching installed Robot libraries. The first search can take a minute.', 'search'));
        }
        if (current.state === 'error') nodes.push(failure(current.error));
        if (current.state === 'idle') {
            nodes.push(el('p', 'empty', 'Enter a keyword name or regular expression, for example Browser, Json or ^Get .*'));
        }
        if (current.state === 'loading' || current.state === 'ready') {
            const matcher = workspaceMatcher(current.pattern);
            const own = workspaceKeywords().filter(item => matcher.test(item.name));
            if (own.length) {
                const group = card('user', 'keyword', 'Workspace keywords', own.length);
                for (const item of own) {
                    const row = el('div', 'row');
                    const link = el('button', 'link name', item.name);
                    link.type = 'button';
                    link.addEventListener('click', () => send({ type: 'open', path: item.path, line: item.line, version: versionOf() }));
                    row.append(link, el('span', 'path', item.path), pill(item.uses ? 'Used ×' + item.uses : 'Unused'));
                    group.body.append(row);
                }
                nodes.push(group.section);
            }
        }
        if (current.state === 'ready') {
            const data = current.data;
            const group = card('technical', 'search', 'Library keywords', data.total);
            for (const item of data.entries) {
                group.body.append(keywordRow(item, {
                    badge: pill(item.library, 'kind-technical'),
                    onSource: () => send({ type: 'openKeywordSource', library: item.library, name: item.name }),
                    extra: () => button('Open library', () => {
                        get('libraries-tab').click();
                        chooseLibrary(item.library);
                    }, { icon: 'library' }),
                }));
            }
            if (!data.entries.length) group.body.append(el('p', 'empty', 'No library keyword matches this search.'));
            if (data.truncated) group.body.append(el('p', 'empty', 'Showing the first ' + data.entries.length + ' of ' + data.total + ' matches. Refine the search.'));
            if (data.skipped && data.skipped.length) group.body.append(el('p', 'empty', 'Not searched: ' + data.skipped.join(', ')));
            nodes.push(group.section);
        }
        finder.results.replaceChildren(...nodes);
    }

    // ----- SBOM -----
    const sbom = {};

    function renderSbom() {
        const current = state.sbom;
        const nodes = [];
        if (current.state === 'loading') nodes.push(loading('Generating the SBOM. This can take several minutes.', 'sbom'));
        if (current.state === 'error') nodes.push(failure(current.error));
        if (current.state === 'ready') {
            const data = current.data;
            const tiles = el('div', 'kpis');
            tiles.append(
                tile('resource', 'resource', data.components, 'Components'),
                tile('graph', 'suite', data.relationships, 'Relationships'));
            if (data.audited) {
                tiles.append(
                    tile('findings', data.affected ? 'unresolved' : 'user', data.affected, 'Affected packages'),
                    tile('tag', data.advisories ? 'unresolved' : 'user', data.advisories, 'Advisories'));
            }
            const summary = card('technical', 'sbom', data.project || 'Python environment');
            const row = el('div', 'row');
            row.append(el('span', 'path label', 'Interpreter'), el('span', 'value', data.interpreter));
            summary.body.append(row);
            if (!data.audited) summary.body.append(el('p', 'empty', 'Vulnerability audit was not requested.'));
            const files = card('resource', 'resource', 'Reports', data.artifacts.length);
            const labels = {
                'sbom-report.html': ['Open HTML report', 'external'], 'sbom-report.xlsx': ['Open Excel report', 'sheet'],
                'sbom.cdx.json': ['Open CycloneDX JSON', 'json'], 'vulnerabilities.json': ['Open vulnerabilities JSON', 'json'],
            };
            const order = ['sbom-report.html', 'sbom.cdx.json', 'vulnerabilities.json', 'sbom-report.xlsx'];
            const rank = name => order.includes(name) ? order.indexOf(name) : order.length;
            for (const name of [...data.artifacts].sort((a, b) => rank(a) - rank(b))) {
                const [label, icon] = labels[name] || ['Open ' + name, 'json'];
                const item = el('div', 'row');
                item.append(button(label, () => send({ type: 'openArtifact', name }), { icon }), el('span', 'path', name));
                files.body.append(item);
            }
            nodes.push(tiles, summary.section, files.section);
        }
        sbom.results.replaceChildren(...nodes);
    }

    // ----- Package details (same content as the web application) -----
    const pkg = {};

    function safeLink(url, label) {
        let parsed;
        try {
            parsed = new URL(url);
            if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') throw new Error('Unsupported link');
        } catch (error) {
            return el('span', '', label + (label === url ? '' : ': ' + url));
        }
        const link = el('a', 'ext-link', label);
        link.href = parsed.href;
        link.title = parsed.href;
        link.addEventListener('click', event => {
            event.preventDefault();
            send({ type: 'openLink', url: parsed.href });
        });
        return link;
    }

    function buildPackageDialog() {
        const dialog = el('dialog', 'package-dialog');
        dialog.setAttribute('aria-labelledby', 'package-title');
        const head = el('div', 'dialog-head');
        const title = el('h2', '', 'Package details');
        title.id = 'package-title';
        const version = pill('');
        const close = el('button', 'icon-button bordered');
        close.type = 'button';
        close.title = 'Close';
        close.setAttribute('aria-label', 'Close package details');
        close.append(iconEl('close'));
        close.addEventListener('click', () => dialog.close());
        head.append(title, version, close);
        const body = el('div', 'dialog-body');
        dialog.append(head, body);
        dialog.addEventListener('click', event => {
            if (event.target === dialog) dialog.close();
        });
        document.body.append(dialog);
        Object.assign(pkg, { dialog, title, version, body, name: '' });
    }

    function openPackage(name, installedVersion) {
        pkg.name = name;
        pkg.title.textContent = name;
        pkg.version.textContent = installedVersion || '';
        pkg.body.replaceChildren(el('p', 'empty', 'Loading package details...'));
        if (!pkg.dialog.open) pkg.dialog.showModal();
        send({ type: 'package', name });
    }

    function renderPackage(entry) {
        if (entry.state === 'loading') return;
        if (entry.state === 'error') {
            pkg.body.replaceChildren(failure(entry.error, () => openPackage(pkg.name, pkg.version.textContent)));
            return;
        }
        const details = entry.data;
        pkg.title.textContent = details.name;
        pkg.version.textContent = details.version;
        const nodes = [];
        const copy = el('button', 'icon-button bordered');
        copy.type = 'button';
        copy.title = 'Copy install requirement';
        copy.setAttribute('aria-label', 'Copy install requirement');
        copy.append(iconEl('copy'));
        copy.addEventListener('click', () => send({ type: 'copyText', text: details.name + '==' + details.version }));
        const actions = el('div', 'actions');
        actions.append(copy);
        nodes.push(actions);
        if (details.summary) nodes.push(el('p', 'package-summary', details.summary));
        const meta = el('dl', 'package-meta');
        const add = (label, value) => {
            if (!value) return;
            const term = el('dt', '', label);
            const description = el('dd');
            if (label === 'Homepage') description.append(safeLink(value, value));
            else description.textContent = value;
            meta.append(term, description);
        };
        add('Author', (details.author || '') + (details.author_email ? ' <' + details.author_email + '>' : ''));
        add('License', details.license);
        add('Homepage', details.homepage);
        add('Python requirement', details.requires_python);
        add('Install location', details.location);
        add('Import modules', (details.modules || []).join(', '));
        add('Installer', details.installer);
        nodes.push(meta);
        if ((details.project_urls || []).length) {
            const section = el('section', 'package-section');
            const list = el('ul', 'package-list');
            for (const item of details.project_urls) {
                const separator = item.indexOf(',');
                const label = separator < 0 ? 'Project' : item.slice(0, separator).trim();
                const url = separator < 0 ? item.trim() : item.slice(separator + 1).trim();
                const row = el('li');
                row.append(safeLink(url, label));
                list.append(row);
            }
            section.append(el('h3', '', 'Project links'), list);
            nodes.push(section);
        }
        for (const [label, values] of [['Requires', details.requires || []], ['Required by', details.required_by || []]]) {
            if (!values.length) continue;
            const section = el('section', 'package-section');
            const group = el('details');
            group.append(el('summary', '', label + ' (' + values.length + ')'));
            const list = el('ul', 'package-list');
            for (const value of values) list.append(el('li', '', value));
            group.append(list);
            section.append(group);
            nodes.push(section);
        }
        pkg.body.replaceChildren(...nodes);
    }

    // ----- Setup -----
    function init() {
        buildPackageDialog();
        get('interpreter-slot').replaceChildren(interpreterBar());
        get('environment-body').replaceChildren();
        libs.detail = el('section', 'split-detail');
        get('libraries-body').replaceChildren(
            header('Libraries', 'Installed Robot Framework libraries and their documentation.', []), buildPicker(), libs.detail);

        const form = el('form', 'inline');
        const input = el('input');
        input.type = 'search';
        input.placeholder = 'Keyword name or regular expression';
        input.setAttribute('aria-label', 'Keyword search');
        const submit = button('Search', () => {}, { primary: true, icon: 'search' });
        submit.type = 'submit';
        form.append(input, submit);
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (input.value.trim()) runSearch(input.value.trim());
        });
        finder.results = el('div');
        get('keywords-body').replaceChildren(
            header('Keyword search', 'Find keywords in your workspace and in installed Robot libraries.', []), form, finder.results);

        const sbomForm = el('form', 'inline');
        const audit = el('label', 'check');
        const box = el('input');
        box.type = 'checkbox';
        box.checked = state.sbom.vulnerabilities;
        box.addEventListener('change', () => { state.sbom.vulnerabilities = box.checked; });
        audit.append(box, 'Vulnerability audit');
        const library = el('input');
        library.placeholder = 'Library or package (optional)';
        library.setAttribute('aria-label', 'Library or package');
        library.title = 'A library such as SeleniumLibrary or a package such as robotframework-seleniumlibrary';
        const generate = button('Generate SBOM', () => {}, { primary: true, icon: 'play' });
        generate.type = 'submit';
        sbomForm.append(audit, clearable(library), generate);
        sbomForm.addEventListener('submit', event => {
            event.preventDefault();
            state.sbom = { state: 'loading', vulnerabilities: box.checked, library: library.value.trim() };
            renderSbom();
            send({ type: 'sbom', vulnerabilities: box.checked, library: library.value.trim() });
        });
        sbom.results = el('div');
        get('sbom-body').replaceChildren(
            header('SBOM & Vulnerabilities', 'CycloneDX inventory of the selected Python environment.', []),
            sbomForm,
            el('p', 'section-copy', 'The vulnerability audit sends package names and versions to PyPI advisory services through pip-audit.'),
            sbom.results);
        renderEnvironment();
        renderLibraryList();
        renderLibraryDetail();
        renderSearch();
        renderSbom();
        send({ type: 'interpreters' });
    }

    init();

    return {
        activate(tab) {
            if ((tab === 'environment' || tab === 'libraries') && state.environment.state === 'idle') loadEnvironment(false);
        },
        receive(message) {
            const { kind, state: status, data, error } = message;
            if (kind === 'interpreters') {
                state.interpreters = { ...state.interpreters, state: status, error };
                if (data) state.interpreters = { ...state.interpreters, list: data.list, selected: data.selected };
                syncBars();
                if (data && data.changed) resetForInterpreter();
            } else if (kind === 'environment') {
                state.environment = { ...state.environment, state: status, data: data || state.environment.data, error };
                renderEnvironment();
                renderLibraryList();
            } else if (kind === 'library') {
                state.libraries.details[message.key] = { state: status, data, error };
                if (message.key === state.libraries.selected) renderLibraryDetail();
            } else if (kind === 'search') {
                state.search = { state: status, pattern: state.search.pattern, data, error };
                renderSearch();
            } else if (kind === 'package') {
                if (message.key === pkg.name) renderPackage({ state: status, data, error });
            } else if (kind === 'sbom') {
                state.sbom = { ...state.sbom, state: status, data, error };
                renderSbom();
            }
        },
    };
}

module.exports = { createTools };
