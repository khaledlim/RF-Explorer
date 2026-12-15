'use strict';

const MINUTE = 60000;

// Runs `rf-explorer inspect` for the Environment, Libraries, Keyword search and SBOM views.
function createInspector({ vscode, fs, path, os, execute, storagePath, post, memento, onInterpreterChange }) {
    const running = new Map();
    const trusted = new Set();
    const libdocs = new Map();
    const libraries = new Map();
    const packages = new Map();
    const links = new Set();
    const artifacts = new Map();
    const known = new Map();
    const INTERPRETER_KEY = 'rfExplorer.interpreter';
    const RECENT_KEY = 'rfExplorer.recentInterpreters';
    const validItem = item => Boolean(item) && typeof item.path === 'string' && item.path !== '' && !item.path.startsWith('-');
    let environment;
    let detected;
    let chosen = memento?.get(INTERPRETER_KEY);
    let recent = (memento?.get(RECENT_KEY) || []).filter(validItem).slice(0, 5);
    let target = '';
    for (const item of recent) known.set(item.path, item);
    if (validItem(chosen)) {
        target = chosen.path;
        known.set(target, chosen);
    } else {
        chosen = undefined;
    }

    const targetArgs = () => (target ? [`--target=${target}`] : []);
    // Server interpreter entries use the empty value: they are the one RF Explorer itself runs on.
    const valueOf = item => (item.server ? '' : item.path);

    function interpreterList() {
        const list = [...(detected || [])];
        for (const item of known.values()) if (!list.some(entry => valueOf(entry) === valueOf(item))) list.push(item);
        return list;
    }

    function interpreterState(changed) {
        return { selected: target, list: interpreterList(), changed: Boolean(changed) };
    }

    // Interpreters the user typed in are remembered, like the web application's recent list.
    function useInterpreter(value, item, entered = false) {
        target = value;
        chosen = value ? item : undefined;
        if (item && value) known.set(value, item);
        if (entered && item && value) {
            recent = [item, ...recent.filter(entry => entry.path !== item.path)].slice(0, 5);
            void memento?.update(RECENT_KEY, recent);
        }
        void memento?.update(INTERPRETER_KEY, chosen);
        for (const kind of ['environment', 'library', 'search', 'package', 'sbom']) cancel(kind);
        environment = undefined;
        packages.clear();
        libraries.clear();
        libdocs.clear();
        artifacts.clear();
        // What the workspace scan resolved (libraries, installed resources) depends on the interpreter.
        if (onInterpreterChange) onInterpreterChange(target);
    }

    // Like the web application, the search for virtual environments starts in the folders it is told about:
    // the open workspace folders and the folders listed in the rfExplorer.interpreterFolders setting.
    function searchEnvironment() {
        const configured = vscode.workspace.getConfiguration('rfExplorer').get('interpreterFolders', []);
        const folders = [
            ...(vscode.workspace.workspaceFolders || []).filter(folder => folder.uri.scheme === 'file').map(folder => folder.uri.fsPath),
            ...(Array.isArray(configured) ? configured : []),
        ].filter(folder => typeof folder === 'string' && path.isAbsolute(folder) && !folder.includes(path.delimiter));
        const existing = process.env.RF_EXPLORER_INTERPRETER_ROOTS;
        return { ...process.env, RF_EXPLORER_INTERPRETER_ROOTS: [...(existing ? [existing] : []), ...new Set(folders)].join(path.delimiter) };
    }

    const safeName = name => String(name).replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._]+|[._]+$/g, '').slice(0, 80) || 'library';
    const notify = message => vscode.window.showErrorMessage(`RF Explorer: ${message}`);

    async function readResult(file) {
        try {
            return JSON.parse(await fs.readFile(file, 'utf8'));
        } catch (error) {
            return undefined;
        }
    }

    async function inspect(kind, args, { timeout, signal, env }) {
        if (!vscode.workspace.isTrusted) throw new Error('Trust this workspace before running RF Explorer.');
        const executable = vscode.workspace.getConfiguration('rfExplorer').get('executable', 'rf-explorer');
        const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'rf-explorer-inspect-'));
        const output = path.join(directory, 'result.json');
        try {
            try {
                await execute(executable, ['inspect', kind, ...args, '--output', output],
                    { windowsHide: true, timeout, maxBuffer: 8 * 1024 * 1024, signal, ...(env ? { env } : {}) });
            } catch (error) {
                if (signal.aborted) throw error;
                if (error.code === 'ENOENT') {
                    throw new Error('RF Explorer is not on PATH. Install it or set RF Explorer: Executable.');
                }
                const failed = await readResult(output);
                if (failed && failed.ok === false) throw new Error(failed.error);
                throw new Error(`RF Explorer inspection failed. Check that your installation supports "inspect ${kind}".\n` +
                    `${(error.stderr || error.stdout || error.message || '').trim()}`);
            }
            const result = await readResult(output);
            if (!result || result.ok !== true) throw new Error((result && result.error) || 'RF Explorer returned no result.');
            return result.data;
        } finally {
            await fs.rm(directory, { recursive: true, force: true });
        }
    }

    // Long inspections show a spinner in VS Code's status bar, even when another tab or window is in front.
    const PROGRESS = {
        interpreters: 'Detecting Python interpreters', environment: 'Scanning the Python environment',
        library: 'Loading library documentation', search: 'Searching Robot libraries',
        sbom: 'Generating the SBOM', package: 'Reading package details',
    };

    function withStatus(kind, task) {
        if (!vscode.window.withProgress || !vscode.ProgressLocation) return task();
        return vscode.window.withProgress(
            { location: vscode.ProgressLocation.Window, title: `RF Explorer: ${PROGRESS[kind] || 'Working'}\u2026` }, task);
    }

    async function run(kind, key, produce) {
        const id = `${kind}:${key}`;
        running.get(id)?.controller.abort();
        const entry = { controller: new AbortController(), kind, key };
        running.set(id, entry);
        post({ type: 'inspect', kind, key, state: 'loading' });
        try {
            const data = await withStatus(kind, () => produce(entry.controller.signal));
            if (running.get(id) === entry) post({ type: 'inspect', kind, key, state: 'ready', data });
        } catch (error) {
            if (running.get(id) === entry) {
                post({ type: 'inspect', kind, key, state: 'error', error: error.message });
            }
        } finally {
            if (running.get(id) === entry) running.delete(id);
        }
    }

    function cancel(kind) {
        for (const [id, entry] of [...running]) {
            if (entry.kind !== kind) continue;
            entry.controller.abort();
            running.delete(id);
            post(kind === 'library'
                ? { type: 'inspect', kind, key: entry.key, state: 'error', error: 'Cancelled.' }
                : { type: 'inspect', kind, key: entry.key, state: 'idle' });
        }
    }

    function trust(...sources) {
        for (const source of sources) if (typeof source === 'string' && source) trusted.add(path.resolve(source));
    }

    function validText(value, limit) {
        return typeof value === 'string' && value.trim().length > 0 && value.length <= limit;
    }

    // Normalized http(s) URL, or undefined for anything else.
    function httpLink(value) {
        try {
            const url = new URL(String(value).trim());
            return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : undefined;
        } catch (error) {
            return undefined;
        }
    }

    // Library documentation, kept for the sources of its keywords.
    async function fetchLibrary(name, signal, withLibdoc) {
        const args = [`--name=${name}`, ...targetArgs()];
        let folder;
        if (withLibdoc) {
            folder = path.join(storagePath, 'libdoc', safeName(name));
            await fs.mkdir(folder, { recursive: true });
            args.push(`--libdoc-dir=${folder}`);
        }
        const data = await inspect('library', args, { timeout: 3 * MINUTE, signal });
        if (data.libdoc_artifact && folder) libdocs.set(name, path.join(folder, data.libdoc_artifact));
        trust(data.source, ...data.entries.map(entry => entry.source));
        const library = {
            name: data.name, version: data.version, scope: data.scope, source: data.source, line: data.line,
            libdoc_artifact: data.libdoc_artifact, doc_html: data.doc_html,
            entries: data.entries.map(({ name: keyword, args: keywordArgs, doc_html: docHtml, source, line }) =>
                ({ name: keyword, args: keywordArgs, doc_html: docHtml, source, line })),
        };
        libraries.set(name, library);
        return library;
    }

    async function showSource(file, lineNumber) {
        if (typeof file !== 'string' || !trusted.has(path.resolve(file))) {
            throw new Error('This source file was not reported by a library inspection.');
        }
        const line = Number.isSafeInteger(lineNumber) && lineNumber > 0 ? lineNumber - 1 : undefined;
        await vscode.window.showTextDocument(vscode.Uri.file(file), {
            selection: line === undefined ? undefined : new vscode.Range(line, 0, line, 0),
            viewColumn: vscode.ViewColumn.Beside,
        });
    }

    const handlers = {
        // Python interpreters and virtual environments that the Environment, Libraries, Search and SBOM tabs can inspect.
        async interpreters(message) {
            if (detected && !message.refresh) {
                post({ type: 'inspect', kind: 'interpreters', key: '', state: 'ready', data: interpreterState() });
                return;
            }
            await run('interpreters', '', async signal => {
                const data = await inspect('interpreters', message.refresh ? ['--refresh'] : [],
                    { timeout: 3 * MINUTE, signal, env: searchEnvironment() });
                detected = data.interpreters;
                return interpreterState();
            });
        },

        async selectInterpreter(message) {
            const value = typeof message.path === 'string' ? message.path : '';
            if (value && !known.has(value) && !(detected || []).some(item => valueOf(item) === value)) {
                throw new Error('Choose an interpreter from the list or enter its path.');
            }
            if (value !== target) {
                const item = value ? known.get(value) || detected.find(entry => valueOf(entry) === value) : undefined;
                useInterpreter(value, item);
            }
            post({ type: 'inspect', kind: 'interpreters', key: '', state: 'ready', data: interpreterState(true) });
        },

        // Like the web application's "Enter interpreter path...": a virtual environment folder or a Python executable.
        async enterInterpreter() {
            const typed = await vscode.window.showInputBox({
                title: 'Python interpreter',
                prompt: 'Path to a virtual environment folder, a conda environment or a Python executable',
                placeHolder: process.platform === 'win32' ? 'C:\\projects\\tests\\.venv' : '/home/me/tests/.venv',
                ignoreFocusOut: true,
                validateInput: value => (value.trim().startsWith('-') ? 'Enter a folder or file path.' : undefined),
            });
            const folder = typeof typed === 'string' ? typed.trim().replace(/^"(.*)"$/, '$1').trim() : '';
            if (!folder || folder.startsWith('-')) return;
            await run('interpreters', '', async signal => {
                const item = await inspect('interpreter', [`--path=${folder}`], { timeout: 2 * MINUTE, signal });
                useInterpreter(valueOf(item), item, true);
                return interpreterState(true);
            });
        },

        async environment(message) {
            if (environment && !message.refresh) {
                post({ type: 'inspect', kind: 'environment', key: '', state: 'ready', data: environment });
                return;
            }
            packages.clear();
            await run('environment', '', async signal => {
                const { python, ...data } = await inspect('environment', targetArgs(), { timeout: 5 * MINUTE, signal });
                environment = { ...data, python_modules: python.length };
                return environment;
            });
        },

        async library(message) {
            if (!validText(message.name, 250) || message.name.trim().startsWith('-')) {
                post({ type: 'inspect', kind: 'library', key: String(message.name), state: 'error', error: 'Enter a valid library name.' });
                return;
            }
            const name = message.name.trim();
            await run('library', name, signal => fetchLibrary(name, signal, true));
        },

        async searchKeywords(message) {
            if (!validText(message.pattern, 200)) {
                post({ type: 'inspect', kind: 'search', key: '', state: 'error', error: 'Enter a keyword or regular expression.' });
                return;
            }
            await run('search', '', async signal => {
                const data = await inspect('search', [`--pattern=${message.pattern}`, ...targetArgs()], { timeout: 10 * MINUTE, signal });
                return {
                    ...data,
                    entries: data.entries.map(({ name, library, args, doc_html: docHtml }) => ({ name, library, args, doc_html: docHtml })),
                };
            });
        },

        async sbom(message) {
            const library = typeof message.library === 'string' ? message.library.trim() : '';
            if (library.length > 250 || library.startsWith('-')) {
                post({ type: 'inspect', kind: 'sbom', key: '', state: 'error', error: 'Enter a valid library name.' });
                return;
            }
            await run('sbom', '', async signal => {
                const folder = path.join(storagePath, 'sbom');
                await fs.rm(folder, { recursive: true, force: true });
                await fs.mkdir(folder, { recursive: true });
                const args = [`--output-dir=${folder}`, ...targetArgs()];
                if (message.vulnerabilities === true) args.push('--vulnerabilities');
                if (library) args.push(`--library=${library}`);
                const data = await inspect('sbom', args, { timeout: 30 * MINUTE, signal });
                artifacts.clear();
                for (const name of data.artifacts) artifacts.set(name, path.join(folder, name));
                // The SBOM can take minutes: say when it is ready, wherever the user is.
                const summary = `${data.components} components${data.audited ? `, ${data.affected} affected package${data.affected === 1 ? '' : 's'}` : ''}`;
                if (artifacts.has('sbom-report.html')) {
                    void Promise.resolve(vscode.window.showInformationMessage(`RF Explorer: SBOM generated (${summary}).`, 'Open report'))
                        .then(choice => (choice === 'Open report' ? handlers.openArtifact({ name: 'sbom-report.html' }) : undefined))
                        .catch(error => notify(error.message));
                }
                return data;
            });
        },

        async package(message) {
            if (!validText(message.name, 250) || message.name.trim().startsWith('-')) {
                post({ type: 'inspect', kind: 'package', key: String(message.name), state: 'error', error: 'Enter a valid package name.' });
                return;
            }
            const name = message.name.trim();
            const cached = packages.get(name);
            if (cached) {
                post({ type: 'inspect', kind: 'package', key: name, state: 'ready', data: cached });
                return;
            }
            await run('package', name, async signal => {
                const data = await inspect('package', [`--name=${name}`, ...targetArgs()], { timeout: 3 * MINUTE, signal });
                // Only links the package metadata itself provides can be opened from the view.
                for (const entry of [data.homepage, ...(data.project_urls || []).map(item => item.slice(item.indexOf(',') + 1))]) {
                    const link = httpLink(entry);
                    if (link) links.add(link);
                }
                packages.set(name, data);
                return data;
            });
        },

        async openLink(message) {
            const link = httpLink(message.url);
            if (!link || !links.has(link)) throw new Error('This link was not provided by package metadata.');
            await vscode.env.openExternal(vscode.Uri.parse(link));
        },

        async copyText(message) {
            if (!validText(message.text, 300)) throw new Error('Nothing to copy.');
            await vscode.env.clipboard.writeText(message.text);
            vscode.window.showInformationMessage(`Copied ${message.text}`);
        },

        async openLibdoc(message) {
            const file = libdocs.get(message.name);
            if (!file) throw new Error('This libdoc page is no longer available. Load the library again.');
            await vscode.env.openExternal(vscode.Uri.file(file));
        },

        async openArtifact(message) {
            const file = artifacts.get(message.name);
            if (!file) throw new Error('This report is no longer available. Generate the SBOM again.');
            if (file.toLowerCase().endsWith('.json')) {
                await vscode.window.showTextDocument(vscode.Uri.file(file), { viewColumn: vscode.ViewColumn.Beside });
            } else {
                await vscode.env.openExternal(vscode.Uri.file(file));
            }
        },

        async openSource(message) {
            await showSource(message.path, message.line);
        },

        // Search results carry no location: the library is inspected the first time one is opened.
        async openKeywordSource(message) {
            if (!validText(message.library, 250) || message.library.trim().startsWith('-') || !validText(message.name, 250)) {
                throw new Error('This keyword cannot be located.');
            }
            const library = message.library.trim();
            const data = libraries.get(library) ?? await withStatus('library', () => fetchLibrary(library, new AbortController().signal, false));
            const keyword = data.entries.find(entry => entry.name === message.name);
            if (!keyword?.source) throw new Error(`No source file is available for "${message.name}".`);
            await showSource(keyword.source, keyword.line);
        },

        async cancel(message) {
            cancel(message.kind);
        },
    };

    return {
        // The interpreter chosen for inspections ('' for the one RF Explorer runs in).
        target: () => target,
        // Runs a one-off inspection (for example a Robocop tool) that is not tied to a view.
        tool(kind, args, timeout) {
            return inspect(kind, args, { timeout, signal: new AbortController().signal });
        },
        // Returns a promise for handled messages and false for messages that belong elsewhere.
        handle(message) {
            const handler = Object.hasOwn(handlers, message?.type) ? handlers[message.type] : undefined;
            return handler ? handler(message).catch(error => notify(error.message)) : false;
        },
        dispose() {
            for (const entry of running.values()) entry.controller.abort();
            running.clear();
        },
    };
}

module.exports = { createInspector };
