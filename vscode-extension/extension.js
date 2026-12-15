'use strict';
const vscode = require('vscode');
const path = require('node:path');
const fs = require('node:fs/promises');
const os = require('node:os');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { auditView } = require('./audit-view');
const { artifactPage } = require('./artifact-page');
const { createInspector } = require('./inspector');

const execute = promisify(execFile);
const ARTIFACT_LIMIT = 10 * 1024 * 1024;
function isInside(root, file) {
    const relative = path.relative(root, file);
    return relative !== '' && relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative);
}

function localPath(value) {
    if (typeof value !== 'string' || !path.isAbsolute(value)) return false;
    return path.sep === '\\' ? /^[A-Za-z]:[\\/]/.test(value) : !value.startsWith('//');
}

async function readReport(file) {
    if (!localPath(file) || path.basename(file) !== 'robocop.json') {
        throw new Error('Select a local RF Explorer robocop.json file.');
    }
    const data = JSON.parse(await fs.readFile(file, 'utf8'));
    if (data?.format !== 'rf-explorer-robocop-v1' || !localPath(data.project) || !Array.isArray(data.findings)) {
        throw new Error('This file is not an RF Explorer Robocop report.');
    }
    return data;
}

function activate(context) {
    const collection = vscode.languages.createDiagnosticCollection('rf-explorer-robocop');
    const pendingKey = 'pendingRobocopImport';
    const output = vscode.window.createOutputChannel('RF Explorer Diagnostics');
    const status = vscode.window.createStatusBarItem();
    status.name = 'RF Explorer Audit Diagnostics';
    status.command = 'rfExplorer.showDiagnosticsLog';
    const inWorkspace = project => vscode.workspace.workspaceFolders?.some(folder =>
        folder.uri.scheme === 'file' && path.relative(folder.uri.fsPath, project) === '');
    let panel, active, refreshTimer;
    let configInfo;
    const sameFile = (first, second) => Boolean(first && second) && path.relative(path.resolve(first), path.resolve(second)) === '';
    let findings = [];
    let findingsVersion = 0;
    let viewStatus = '';
    let robocopBusy = false;
    let graphView, graphRequest = 0, graphCache;
    const inspector = createInspector({
        vscode, fs, path, os, execute,
        storagePath: context.globalStorageUri?.fsPath || path.join(os.tmpdir(), 'rf-explorer'),
        post: message => void panel?.webview.postMessage(message),
        memento: context.workspaceState,
        // The scan resolves libraries and installed resources with the interpreter, so it is redone when that changes.
        onInterpreterChange: () => {
            graphCache = undefined;
            const view = graphView;
            if (view?.project) void run(() => loadGraph(view.project, view.file, false, false));
        },
    });

    function sendFindings(message) {
        viewStatus = message;
        void panel?.webview.postMessage({
            type: 'findings', status: message, version: findingsVersion,
            canFix: Boolean(active?.canRefresh), busy: robocopBusy,
            items: findings.map(({ file, diagnostic }) => ({
                file: path.relative(active.project, file), rule: diagnostic.code,
                message: diagnostic.message, line: diagnostic.range.start.line + 1,
                column: diagnostic.range.start.character + 1,
                severity: diagnostic.severity === vscode.DiagnosticSeverity.Error ? 'E' :
                    diagnostic.severity === vscode.DiagnosticSeverity.Warning ? 'W' : 'I',
            })),
        });
    }

    function sendGraph(select = false) {
        if (graphView) void panel?.webview.postMessage({
            type: 'graph', version: graphRequest, title: graphView.title,
            graph: graphView.graph, inventory: graphView.inventory, status: graphView.status, select,
            loading: Boolean(graphView.loading),
            canPickFile: Boolean(graphView.files?.length),
        });
    }

    async function workspaceFile(view, target) {
        const root = await fs.realpath(view.project);
        const file = await fs.realpath(path.resolve(root, target));
        if (!isInside(root, file) || !(await fs.stat(file)).isFile()) {
            throw new Error('This item does not point to a file inside the workspace.');
        }
        return file;
    }

    const pause = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

    // Asks the language server (RobotCode) where a library import or keyword call is defined.
    async function revealDefinition(view, version, site, fallback) {
        if (typeof site.path !== 'string' || !Number.isSafeInteger(site.line) || !Number.isSafeInteger(site.column) ||
            site.line < 1 || site.column < 1) {
            throw new Error('This item has no valid source location.');
        }
        const uri = vscode.Uri.file(await workspaceFile(view, site.path));
        if (version !== graphRequest) return;
        // Opening the model lets the language server index the file before the first lookup.
        await vscode.workspace.openTextDocument(uri);
        const robotCode = vscode.extensions.getExtension('d-biehl.robotcode');
        const position = new vscode.Position(site.line - 1, site.column - 1);
        let target;
        for (let attempt = 0; attempt < (robotCode ? 3 : 1) && !target; attempt++) {
            if (attempt) await pause(1000);
            const found = await vscode.commands.executeCommand('vscode.executeDefinitionProvider', uri, position);
            target = (found || []).map(item => item.targetUri
                ? { uri: item.targetUri, range: item.targetSelectionRange || item.targetRange } : item)
                .find(item => item?.uri?.scheme === 'file');
        }
        if (version !== graphRequest) return;
        if (target) {
            await vscode.window.showTextDocument(target.uri, { selection: target.range, viewColumn: vscode.ViewColumn.Beside });
            return;
        }
        if (fallback.path && view.external?.has(path.resolve(view.project, fallback.path))) {
            return openWorkspaceFile(view, version, fallback.path, fallback.line);
        }
        vscode.window.showInformationMessage('No definition was found. Install the RobotCode extension and select ' +
            'the Python environment that provides this library, then try again.');
    }

    async function openWorkspaceFile(view, version, target, line) {
        const root = await fs.realpath(view.project);
        const resolved = path.resolve(root, target);
        // Library sources outside the project open only when the audit itself reported them.
        const listed = view.external?.has(resolved);
        const file = await fs.realpath(resolved);
        if (version !== graphRequest) return;
        if ((!listed && !isInside(root, file)) || !(await fs.stat(file)).isFile()) {
            throw new Error('This item does not point to a file inside the workspace.');
        }
        const selection = Number.isSafeInteger(line) && line > 0 ? new vscode.Range(line - 1, 0, line - 1, 0) : undefined;
        await vscode.window.showTextDocument(vscode.Uri.file(file), { selection, viewColumn: vscode.ViewColumn.Beside });
    }

    // Shows a Robot Framework log or report next to its sibling inside VS Code, like the web audit does.
    async function previewArtifact(view, version, target) {
        const root = await fs.realpath(view.project);
        const file = await fs.realpath(path.resolve(root, target));
        const name = path.basename(file).toLowerCase();
        if (!isInside(root, file) || (name !== 'log.html' && name !== 'report.html') || !(await fs.stat(file)).isFile()) {
            throw new Error('This file is not a Robot Framework log or report inside the workspace.');
        }
        if (version !== graphRequest) return;
        const read = async candidate => {
            try {
                const real = await fs.realpath(candidate);
                const stat = await fs.stat(real);
                if (!isInside(root, real) || !stat.isFile() || stat.size > ARTIFACT_LIMIT) return undefined;
                return await fs.readFile(real, 'utf8');
            } catch (error) {
                return undefined;
            }
        };
        const kind = name === 'log.html' ? 'log' : 'report';
        const other = kind === 'log' ? 'report' : 'log';
        const pages = { [kind]: await read(file), [other]: await read(path.join(path.dirname(file), `${other}.html`)) };
        if (pages[kind] === undefined) {
            await vscode.env.openExternal(vscode.Uri.file(file));
            vscode.window.showInformationMessage(`${path.basename(file)} is too large to preview here; it was opened in your browser.`);
            return;
        }
        const folder = path.relative(root, path.dirname(file)).split(path.sep).join('/') || '.';
        const titles = { log: `Log \u2014 ${folder}`, report: `Report \u2014 ${folder}` };
        const preview = vscode.window.createWebviewPanel('rfExplorer.artifact', `${kind === 'log' ? 'Log' : 'Report'}: ${folder}`,
            vscode.ViewColumn.Beside, { enableScripts: true, localResourceRoots: [] });
        preview.webview.html = artifactPage({ current: kind, report: pages.report, log: pages.log, titles });
    }

    function showAuditView() {
        if (!panel) {
            const view = vscode.window.createWebviewPanel('rfExplorer.audit', 'RF Explorer: Audit', vscode.ViewColumn.One,
                { enableScripts: true, localResourceRoots: [], retainContextWhenHidden: true });
            panel = view;
            view.onDidDispose(() => { if (panel === view) panel = undefined; });
            view.webview.onDidReceiveMessage(message => {
                if (inspector.handle(message)) return;
                if (message?.type === 'theme' && (message.value === 'dark' || message.value === 'light')) {
                    void context.globalState.update('rfExplorer.theme', message.value);
                    return;
                }
                if (message?.type === 'ready') {
                    sendFindings(viewStatus);
                    sendGraph(graphView?.tab);
                }
                if (message?.type === 'robocop' && (message.action === 'fix' || message.action === 'format')) {
                    return run(() => runRobocopTool(message.action));
                }
                if (message?.type === 'architecture' && graphView) {
                    void run(() => loadGraph(graphView.project, undefined, false, 'graph', true));
                }
                if (message?.type === 'refreshGraph' && graphView) {
                    void run(() => loadGraph(graphView.project, graphView.file, false, 'graph'));
                }
                if (message?.type === 'pickFileGraph' && graphView?.files?.length) {
                    const view = graphView;
                    return run(async () => {
                        const file = await vscode.window.showQuickPick(view.files, {
                            placeHolder: 'Select a .robot or .resource file',
                        });
                        if (file && graphView === view) await loadGraph(view.project, file, false, 'graph', true);
                    });
                }
                if (((message?.type === 'openNode' && Number.isSafeInteger(message.index)) || message?.type === 'open') &&
                    message.version === graphRequest) {
                    const view = graphView;
                    let target, line, site;
                    if (message.type === 'openNode') {
                        const node = view?.graph?.nodes[message.index];
                        target = node?.path || (node?.defined ? view.file : undefined);
                        line = node?.line;
                        site = node?.site;
                    } else {
                        ({ path: target, line, site } = message);
                    }
                    if (view && site) {
                        return run(() => revealDefinition(view, message.version, site, { path: target, line }));
                    }
                    if (view && typeof target === 'string' && target) {
                        return run(() => openWorkspaceFile(view, message.version, target, line));
                    }
                }
                if (message?.type === 'previewArtifact' && message.version === graphRequest && graphView &&
                    typeof message.path === 'string' && message.path) {
                    const view = graphView;
                    return run(() => previewArtifact(view, message.version, message.path));
                }
                if (message?.type === 'openFinding' && message.version === findingsVersion &&
                    Number.isSafeInteger(message.index)) {
                    const entry = findings[message.index];
                    if (entry) void run(async () => {
                        const file = await fs.realpath(entry.file);
                        const root = await fs.realpath(active.project);
                        if (message.version !== findingsVersion) return;
                        if (!isInside(root, file)) {
                            throw new Error('This finding no longer points to a file inside the audited project.');
                        }
                        await vscode.window.showTextDocument(vscode.Uri.file(file),
                            { selection: entry.diagnostic.range, viewColumn: vscode.ViewColumn.Beside });
                    });
                }
            });
            view.webview.html = auditView(context.globalState.get('rfExplorer.theme', 'dark'));
        }
        panel.reveal();
    }

    // Where Robocop's configuration lives for a project (cached until a config file is saved).
    async function robocopConfigInfo(project, { create = false, refresh = false } = {}) {
        if (!create && !refresh && sameFile(configInfo?.project, project)) return configInfo.info;
        const args = [`--path=${project}`];
        if (create) args.push('--create-global');
        const info = await inspector.tool('config', args, 2 * 60000);
        configInfo = { project, info };
        return info;
    }

    // An explicit configuration wins, then the project's own, then the personal RF Explorer file.
    async function effectiveConfig(project, explicit) {
        if (explicit) return explicit;
        try {
            const info = await robocopConfigInfo(project);
            return !info.project && info.global_exists ? info.global : undefined;
        } catch (error) {
            return undefined; // an older RF Explorer without `inspect config`
        }
    }

    // Slow steps (starting Python, importing Robocop) show a progress notification so the command never looks frozen.
    const withNotice = (title, task) => vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title }, task);
    // Scans that can take a while show a spinner in the status bar until they finish.
    const withStatus = (title, task) => vscode.window.withProgress(
        { location: vscode.ProgressLocation.Window, title: `RF Explorer: ${title}` }, task);

    async function openRobocopConfig() {
        const project = active?.project || await pickWorkspace();
        if (!project) return;
        let target = sameFile(active?.project, project) ? active.config : undefined;
        if (!target) {
            let info = await withNotice('RF Explorer: Locating the Robocop configuration\u2026',
                () => robocopConfigInfo(project, { refresh: true }));
            if (info.project) {
                target = info.project;
            } else {
                if (!info.global_exists) {
                    const action = 'Create';
                    if (await vscode.window.showInformationMessage(
                        'Create your personal Robocop config from the RF Explorer template? It applies to projects without their own robocop.toml.',
                        { modal: true }, action) !== action) return;
                    info = await withNotice('RF Explorer: Creating your personal Robocop configuration\u2026',
                        () => robocopConfigInfo(project, { create: true }));
                }
                target = info.global;
            }
        }
        await vscode.window.showTextDocument(vscode.Uri.file(target));
    }

    async function runAudit(project, { graphs = false, diagnostics = true, config } = {}) {
        if (!vscode.workspace.isTrusted) throw new Error('Trust this workspace before running RF Explorer.');
        const executable = vscode.workspace.getConfiguration('rfExplorer').get('executable', 'rf-explorer');
        const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'rf-explorer-vscode-'));
        try {
            const file = path.join(directory, 'robocop.json');
            const graphFile = path.join(directory, 'graphs.json');
            const args = ['audit', '--path', project];
            // Run artifacts are only listed with the graphs; findings refreshes skip them.
            if (!graphs) args.push('--no-executions');
            if (diagnostics) args.push('--export-robocop', file);
            if (graphs) {
                args.push('--variables', '--export-graphs', graphFile);
                const target = inspector.target();
                if (target) args.push(`--target=${target}`);
            }
            if (config) {
                if (!(await fs.stat(config)).isFile()) throw new Error('The audit Robocop configuration is no longer available.');
                args.push('--config', config);
            }
            try {
                await execute(executable, args, { cwd: project, windowsHide: true, timeout: 240000, maxBuffer: 8 * 1024 * 1024 });
            } catch (error) {
                if (error.code === 'ENOENT') throw new Error('RF Explorer is not on PATH. Install it or set RF Explorer: Executable.');
                const option = graphs ? '--export-graphs' : '--export-robocop';
                throw new Error(`RF Explorer audit failed. Check that your installation supports ${option}.\n${(error.stderr || error.stdout || error.message).trim()}`);
            }
            return {
                data: diagnostics ? await readReport(file) : undefined,
                graphs: graphs ? JSON.parse(await fs.readFile(graphFile, 'utf8')) : undefined,
            };
        } finally {
            await fs.rm(directory, { recursive: true, force: true });
        }
    }

    // The scan produces the architecture, every file graph and the inventory at once; switching between them
    // reuses the last scan, and only an explicit refresh (or a new audit) scans again.
    function applyGraphs(graphs, file) {
        const graph = file ? graphs.files[file] : graphs.architecture;
        graphView.loading = false;
        graphView.graph = graph;
        graphView.files = Object.keys(graphs.files).sort((a, b) => a.localeCompare(b));
        graphView.inventory = graphs.inventory;
        graphView.external = new Set((graphs.external || []).map(source => path.resolve(source)));
        graphView.status = !graph ? 'No graph found for this file.' :
            !graph.nodes.length ? 'No Robot Framework dependencies found.' :
                `${graph.nodes.length} nodes · ${graph.edges.length} links${graph.truncated || graphs.truncated ? ' · Graph is truncated' : ''}`;
    }

    // `tab` is the view to show: the Inventory by default, the Graph when a graph was asked for.
    async function loadGraph(project, file, withDiagnostics = false, tab = 'inventory', reuse = false) {
        const request = ++graphRequest;
        const title = file || 'Repository Architecture';
        const cached = reuse && !withDiagnostics && sameFile(graphCache?.project, project) &&
            (!file || graphCache.graphs.files[file]) ? graphCache.graphs : undefined;
        graphView = { project, file, title, tab, loading: true, status: 'Scanning the workspace\u2026 this can take a minute on large projects.' };
        showAuditView();
        if (cached) {
            applyGraphs(cached, file);
            sendGraph(tab);
            return;
        }
        sendGraph(tab);
        try {
            const config = withDiagnostics ? await effectiveConfig(project) : undefined;
            const result = await withStatus('Scanning the workspace\u2026',
                () => runAudit(project, { graphs: true, diagnostics: withDiagnostics, config }));
            if (request !== graphRequest) return;
            graphCache = { project, graphs: result.graphs };
            applyGraphs(result.graphs, file);
            sendGraph();
            if (result.data) await showReport(result.data);
        } catch (error) {
            if (request !== graphRequest) return;
            graphView.loading = false;
            graphView.status = error.message;
            sendGraph();
            throw error;
        }
    }

    async function showImportedAudit(data) {
        const request = ++graphRequest;
        graphView = { project: data.project, title: 'Repository Architecture', tab: 'inventory', loading: true, status: 'Importing audit diagnostics...' };
        showAuditView();
        sendGraph('inventory');
        try {
            await showReport(data);
        } catch (error) {
            graphView.loading = false;
            graphView.status = error.message;
            sendGraph();
            throw error;
        }
        if (request === graphRequest) await loadGraph(data.project);
    }

    async function showReport(data) {
        clearTimeout(refreshTimer);
        // A configuration that RF Explorer injected itself is re-evaluated on each run instead of being pinned.
        const injected = sameFile(configInfo?.project, data.project) && sameFile(data.config, configInfo.info.global);
        const current = active = { project: data.project, config: localPath(data.config) && !injected ? data.config : undefined,
            canRefresh: !data.status || data.status === 'complete', revision: 0, refreshing: true };
        findings = [];
        findingsVersion++;
        sendFindings('Importing audit diagnostics...');
        updateStatus('$(sync~spin) Importing audit diagnostics\u2026');
        try {
            await vscode.window.withProgress({
                location: vscode.ProgressLocation.Notification,
                title: 'Importing audit diagnostics\u2026',
            }, () => publishDiagnostics(data, current));
        } finally {
            current.refreshing = false;
            if (active === current && current.revision) scheduleRefresh(current);
        }
    }

    function updateStatus(text, tooltip = 'Show the RF Explorer Diagnostics log') {
        status.text = text;
        status.tooltip = tooltip;
        status.show();
    }

    async function publishDiagnostics(data, current, revision) {
        const entries = new Map();
        let skipped = 0;
        const root = await fs.realpath(data.project);
        for (const item of data.findings) {
            if (!item || typeof item.file !== 'string' || !item.file ||
                path.isAbsolute(item.file) || typeof item.description !== 'string' ||
                !Number.isSafeInteger(item.line) || item.line < 1) {
                skipped++;
                continue;
            }
            const file = path.resolve(root, item.file);
            if (!isInside(root, file)) { skipped++; continue; }
            let resolved;
            try {
                resolved = await fs.realpath(file);
                if (!(await fs.stat(resolved)).isFile() || !isInside(root, resolved)) { skipped++; continue; }
            } catch (error) {
                if (error.code !== 'ENOENT' && error.code !== 'ENOTDIR') throw error;
                skipped++;
                continue;
            }
            const line = item.line - 1;
            const col = Number.isSafeInteger(item.column) && item.column > 0 ? item.column - 1 : 0;
            const severity = item.severity === 'E' ? vscode.DiagnosticSeverity.Error :
                item.severity === 'W' ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Information;
            const diagnostic = new vscode.Diagnostic(new vscode.Range(line, col, line, col + 1), item.description, severity);
            diagnostic.source = 'RF Explorer / Robocop';
            if (typeof item.rule_id === 'string') diagnostic.code = item.rule_id;
            if (!entries.has(file)) entries.set(file, []);
            entries.get(file).push(diagnostic);
        }
        const refresh = revision !== undefined;
        if (active !== current || (refresh && current.revision !== revision)) return;
        findings = [...entries].flatMap(([file, diagnostics]) => diagnostics.map(diagnostic => ({ file, diagnostic })));
        findingsVersion++;
        collection.clear();
        collection.set([...entries].map(([file, diagnostics]) => [vscode.Uri.file(file), diagnostics]));
        const count = data.findings.length - skipped;
        const message = data.status && data.status !== 'complete'
            ? `Robocop did not complete for this audit (${data.status}). No diagnostics imported.`
            : `Imported ${count} RF Explorer diagnostics${skipped ? ` (${skipped} skipped: invalid location or missing file)` : ''}.`;
        output.appendLine(message);
        sendFindings(refresh ? `${count} current Robocop findings` : message);
        updateStatus(data.status && data.status !== 'complete'
            ? '$(warning) RF Explorer: Robocop incomplete'
            : `$(check) RF Explorer: ${count} imported`, message);
        if (!refresh) {
            vscode.window.showInformationMessage(message);
            if (count) await vscode.commands.executeCommand('workbench.actions.view.problems');
        }
    }

    // Robocop's own formatter and safe fixes; they edit files on disk, so they are never run silently.
    async function runRobocopTool(action) {
        const current = active;
        if (!current?.canRefresh) throw new Error('Run or import an audit first.');
        if (robocopBusy) return;
        const unsaved = vscode.workspace.textDocuments.filter(document => document.isDirty &&
            document.uri.scheme === 'file' && /\.(robot|resource)$/i.test(document.uri.fsPath) &&
            isInside(current.project, document.uri.fsPath));
        if (unsaved.length) {
            throw new Error(`Save your changes first: ${unsaved.length} Robot file${unsaved.length > 1 ? 's have' : ' has'} unsaved edits.`);
        }
        const label = action === 'fix' ? 'safe fixes (robocop check --fix)' : 'formatting (robocop format)';
        const confirmation = await vscode.window.showWarningMessage(
            `Apply Robocop ${label} to ${current.project}? Files on disk will be modified. Commit or back up your work first.`,
            { modal: true }, 'Run');
        if (confirmation !== 'Run') return;
        robocopBusy = true;
        const previous = viewStatus;
        let status = previous;
        sendFindings(`Running Robocop ${action}...`);
        try {
            const args = [`--action=${action}`, `--path=${current.project}`];
            const config = await effectiveConfig(current.project, current.config);
            if (config) args.push(`--config=${config}`);
            const data = await withNotice(`RF Explorer: Running Robocop ${action}\u2026`,
                () => inspector.tool('robocop', args, 10 * 60000));
            const count = data.changed.length;
            output.appendLine(`Robocop ${action}: ${count} file(s) changed.${count ? '\n' + data.changed.join('\n') : ''}`);
            vscode.window.showInformationMessage(count
                ? `Robocop ${action} changed ${count} file${count > 1 ? 's' : ''}. Review them in Source Control, then fix the remaining findings.`
                : `Robocop ${action} had nothing to change. Fix the remaining findings manually.`);
            status = `Robocop ${action}: ${count} file${count === 1 ? '' : 's'} changed. Checking the remaining findings...`;
            current.revision++;
            scheduleRefresh(current);
        } finally {
            robocopBusy = false;
            sendFindings(status);
        }
    }

    function scheduleRefresh(current) {
        clearTimeout(refreshTimer);
        refreshTimer = setTimeout(async () => {
            if (active !== current || current.refreshing) return;
            const revision = current.revision;
            current.refreshing = true;
            sendFindings('Checking saved changes with Robocop...');
            try {
                const { data } = await withStatus('Checking Robocop findings\u2026', async () => runAudit(current.project, {
                    config: await effectiveConfig(current.project, current.config),
                }));
                if (data.status !== 'complete') throw new Error(data.message || `Robocop status: ${data.status}`);
                await publishDiagnostics(data, current, revision);
            } catch (error) {
                if (active === current && current.revision === revision) {
                    const message = `Refresh failed: ${error.message}. Previous diagnostics are retained.`;
                    output.appendLine(message);
                    updateStatus('$(warning) RF Explorer: Refresh failed', message);
                    sendFindings(message);
                }
            } finally {
                current.refreshing = false;
                if (active === current && current.revision !== revision) scheduleRefresh(current);
            }
        }, 400);
    }

    async function importReport(file, confirm) {
        const data = await readReport(file);
        if (!(await fs.stat(data.project)).isDirectory()) {
            throw new Error('The audited project path is not a directory.');
        }
        if (confirm || !inWorkspace(data.project)) {
            const action = 'Open and import';
            if (await vscode.window.showInformationMessage(
                `Import RF Explorer diagnostics for ${data.project}?`, { modal: true }, action
            ) !== action) return;
        }
        if (inWorkspace(data.project)) {
            await showImportedAudit(data);
        } else {
            await context.globalState.update(pendingKey, { file, project: data.project });
            try {
                await vscode.commands.executeCommand('vscode.openFolder', vscode.Uri.file(data.project), true);
            } catch (error) {
                await context.globalState.update(pendingKey, undefined);
                throw error;
            }
        }
    }

    async function run(operation) {
        try {
            await operation();
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            output.appendLine(message);
            updateStatus('$(error) RF Explorer: Action failed', message);
            vscode.window.showErrorMessage(`RF Explorer: ${message}`);
        }
    }

    async function pickWorkspace() {
        const folders = vscode.workspace.workspaceFolders?.filter(folder => folder.uri.scheme === 'file') || [];
        if (!folders.length) throw new Error('Open a local project folder first.');
        const folder = folders.length === 1 ? folders[0] : await vscode.window.showWorkspaceFolderPick();
        return folder?.uri.scheme === 'file' ? folder.uri.fsPath : undefined;
    }

    context.subscriptions.push(collection, output, status,
        { dispose() { clearTimeout(refreshTimer); inspector.dispose(); panel?.dispose(); } },
        vscode.workspace.onDidSaveTextDocument(document => {
            if (document.uri.scheme !== 'file') return;
            const file = document.uri.fsPath;
            const configName = ['robocop.toml', 'pyproject.toml'].includes(path.basename(file).toLowerCase());
            const personal = configInfo?.info.global;
            // The configuration lookup is cached: saving any config file makes it stale, even before an audit exists.
            if (configInfo && ((configName && isInside(configInfo.project, file)) || sameFile(file, personal))) configInfo = undefined;
            if (!active?.canRefresh) return;
            const robot = /\.(robot|resource)$/i.test(file) && isInside(active.project, file);
            const config = !robot && ((configName && isInside(active.project, file)) || sameFile(file, active.config) || sameFile(file, personal));
            if (!robot && !config) return;
            active.revision++;
            scheduleRefresh(active);
        }),
        vscode.commands.registerCommand('rfExplorer.robocopConfig', () => run(openRobocopConfig)),
        vscode.commands.registerCommand('rfExplorer.auditWorkspace', () => run(async () => {
            const project = await pickWorkspace();
            if (project) await loadGraph(project, undefined, true);
        })),
        vscode.commands.registerCommand('rfExplorer.repositoryGraph', () => run(async () => {
            const project = await pickWorkspace();
            if (project) await loadGraph(project, undefined, false, 'graph');
        })),
        vscode.commands.registerCommand('rfExplorer.fileGraph', (uri = vscode.window.activeTextEditor?.document.uri) => run(async () => {
            const folder = uri?.scheme === 'file' && vscode.workspace.getWorkspaceFolder(uri);
            if (!folder || !/\.(robot|resource)$/i.test(uri.fsPath)) {
                throw new Error('Select a Robot or Resource file in a local workspace.');
            }
            const root = await fs.realpath(folder.uri.fsPath);
            const file = await fs.realpath(uri.fsPath);
            if (!isInside(root, file)) throw new Error('Select a file inside the workspace.');
            await loadGraph(root, path.relative(root, file).split(path.sep).join('/'), false, 'graph', true);
        })),
        vscode.commands.registerCommand('rfExplorer.showDiagnosticsLog', () => output.show()),
        vscode.window.registerUriHandler({ handleUri: uri => run(async () => {
            if (uri.path !== '/import') throw new Error('Unknown RF Explorer link.');
            await importReport(new URLSearchParams(uri.query).get('report'), true);
        }) }),
        vscode.commands.registerCommand('rfExplorer.importRobocop', () => run(async () => {
            const files = await vscode.window.showOpenDialog({ filters: { JSON: ['json'] } });
            if (files?.length) await importReport(files[0].fsPath, false);
        }))
    );
    const pending = context.globalState.get(pendingKey);
    if (pending && inWorkspace(pending.project)) {
        void run(async () => {
            await context.globalState.update(pendingKey, undefined);
            const data = await readReport(pending.file);
            if (!inWorkspace(data.project)) throw new Error('The report does not match this workspace.');
            await showImportedAudit(data);
        });
    }
}

module.exports = { activate };
