'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { promisify } = require('node:util');
const { auditView } = require('./audit-view');
const inspectorModule = require('./inspector');
const artifactModule = require('./artifact-page');

const source = fs.readFileSync(path.join(__dirname, 'extension.js'), 'utf8');

for (const [platform, paths, project, report, library] of [
    ['Windows', path.win32, 'C:\\RF Projects\\Demo', 'D:\\Audit Results\\robocop.json', 'C:\\Python\\Lib\\robot\\libraries\\Collections.py'],
    ['macOS', path.posix, '/Users/demo/RF Projects/Demo', '/Users/demo/Audit Results/robocop.json', '/usr/lib/python3/robot/libraries/Collections.py'],
    ['Linux', path.posix, '/home/demo/RF Projects/Demo', '/home/demo/Audit Results/robocop.json', '/usr/lib/python3/robot/libraries/Collections.py'],
]) {
    test(`${platform}: imports findings and removes fixed diagnostics after a save`, { timeout: 20000 }, async () => {
        const file = paths.join(project, 'tests', 'login.robot');
        const unlisted = paths.join(paths.dirname(library), 'Secret.py');
        const stored = {};
        const textDocuments = [];
        const inspectCalls = [];
        const auditArgs = [];
        let lastInspect;
        const globalConfig = paths.join(paths.dirname(report), 'rf-explorer', 'robocop.toml');
        const projectConfig = paths.join(project, 'robocop.toml');
        const configData = { global: globalConfig, global_exists: false, created: false, project: null };
        const toolCalls = () => inspectCalls.filter(args => args[1] === 'robocop');
        const errors = [];
        const infos = [];
        const definitionCalls = [];
        let definitions = [{ uri: { scheme: 'file', fsPath: paths.join(paths.dirname(library), 'Collections.py') },
            range: { start: { line: 1039 } } }];
        const selections = [];
        const imported = [];
        const commands = [];
        const statusTexts = [];
        const messages = [];
        const opened = [];
        const previews = [];
        let graphRuns = 0;
        const progressTitles = [];
        const logFile = paths.join(project, 'results', 'log.html');
        const reportFile = paths.join(project, 'results', 'report.html');
        const outputFile = paths.join(project, 'results', 'output.xml');
        const registered = new Map();
        let onMessage;
        let panel;
        let onSave;
        let resolveFailure;
        let resolveRefresh;
        const failed = new Promise(resolve => { resolveFailure = resolve; });
        const refreshed = new Promise(resolve => { resolveRefresh = resolve; });
        let failRefresh = true;
        let ranRobocop = false;
        let importing = false;
        let handler;
        const vscode = {
            languages: { createDiagnosticCollection: () => ({
                clear() {}, set(entries) { assert.ok(importing || ranRobocop); imported.push(...entries); },
            }) },
            workspace: {
                isTrusted: true,
                textDocuments,
                workspaceFolders: [{ uri: { scheme: 'file', fsPath: project } }],
                onDidSaveTextDocument(callback) { onSave = callback; },
                getConfiguration: () => ({ get: (_, fallback) => fallback }),
                getWorkspaceFolder: () => ({ uri: { fsPath: project } }),
                async openTextDocument() {},
            },
            extensions: { getExtension: () => undefined },
            window: {
                createWebviewPanel: (type, title) => {
                    if (type === 'rfExplorer.artifact') {
                        const preview = { title, webview: {} };
                        previews.push(preview);
                        return preview;
                    }
                    panel = {
                        onDidDispose() {}, reveal() {},
                        webview: {
                            onDidReceiveMessage(callback) { onMessage = callback; },
                            postMessage(message) {
                                messages.push(message);
                                if (message.status?.startsWith('Refresh failed:')) resolveFailure();
                                if (message.status === '0 current Robocop findings') resolveRefresh();
                            },
                        },
                    };
                    return panel;
                },
                createOutputChannel: () => ({ appendLine() {} }),
                createStatusBarItem() {
                    return { show() { statusTexts.push(this.text); } };
                },
                registerUriHandler(value) { handler = value; },
                async withProgress(options, task) {
                    assert.ok([vscode.ProgressLocation.Notification, vscode.ProgressLocation.Window].includes(options.location));
                    if (options.location === vscode.ProgressLocation.Window ||
                        /Robocop configuration|Running Robocop/.test(options.title)) {
                        progressTitles.push(options.title);
                        return task();
                    }
                    assert.equal(options.title, 'Importing audit diagnostics\u2026');
                    importing = true;
                    try { return await task(); } finally { importing = false; }
                },
                showInformationMessage: async (message, options, action) => {
                    if (options?.modal) return action;
                    infos.push(message);
                },
                showErrorMessage: async message => { errors.push(message); },
                showWarningMessage: async (message, options, action) => {
                    assert.equal(options.modal, true);
                    assert.match(message, /Files on disk will be modified/);
                    return action;
                },
                async showTextDocument(uri, options) {
                    opened.push(uri.fsPath);
                    selections.push(options.selection?.start.line);
                },
                async showQuickPick(files) {
                    assert.deepEqual(Array.from(files), ['resources/common.resource', 'tests/login.robot']);
                    return 'resources/common.resource';
                },
            },
            commands: {
                registerCommand(name, callback) { registered.set(name, callback); },
                async executeCommand(command, ...args) {
                    if (command === 'vscode.executeDefinitionProvider') {
                        definitionCalls.push(args);
                        return definitions;
                    }
                    commands.push(command);
                },
            },
            Uri: { file: fsPath => ({ fsPath }) },
            DiagnosticSeverity: { Warning: 1 },
            ProgressLocation: { Notification: 15, Window: 10 },
            ViewColumn: { One: 1 },
            Diagnostic: class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } },
            Range: class { constructor(line, column) { this.start = { line, character: column }; } },
            Position: class { constructor(line, character) { Object.assign(this, { line, character }); } },
        };
        const filesystem = {
            async readFile(value) {
                if (paths.basename(value) === 'result.json') {
                    return JSON.stringify({ ok: true, data: lastInspect === 'config'
                        ? { ...configData } : { action: 'format', changed: ['tests/login.robot'] } });
                }
                if (paths.basename(value) === 'log.html') return '<html><head></head>LOG-DOCUMENT</html>';
                if (paths.basename(value) === 'report.html') return '<html><head></head>REPORT-DOCUMENT</html>';
                if (paths.basename(value) === 'graphs.json') {
                    const architecture = { nodes: [{ id: 'suite', kind: 'suite', label: 'login.robot', path: 'tests/login.robot' }], edges: [] };
                    const graph = { nodes: [{ id: 'test', kind: 'test', label: 'Example Test', defined: true }], edges: [] };
                    const resource = { nodes: [{ id: 'keyword', kind: 'user', label: 'Shared Keyword', defined: true }], edges: [] };
                    const inventory = {
                        summary: { libraries: 1, resources: 0, tests: 1, keywords: 0, technical: 0, variables: 0, tags: 0 },
                        libraries: [{ name: 'Collections', count: 1, path: library, line: 1040, external: true }],
                        suites: [{ name: 'Login', path: 'tests/login.robot', type: 'generic',
                            tests: [{ name: 'Example Test', line: 3, tags: [], calls: [] }] }],
                    };
                    return JSON.stringify({
                        architecture, inventory, external: [library],
                        files: { 'tests/login.robot': graph, 'resources/common.resource': resource },
                    });
                }
                assert.ok(value === report || ranRobocop);
                return JSON.stringify({
                    format: 'rf-explorer-robocop-v1', project, status: 'complete',
                    findings: ranRobocop ? [] : [
                        { file: 'tests/login.robot', line: 7, column: 3, severity: 'W', description: 'Example warning' },
                        { file: '../outside.robot', line: 1, description: 'Outside the project' },
                    ],
                });
            },
            async realpath(value) { assert.ok([project, file, library, unlisted, logFile, reportFile, outputFile].includes(value)); return value; },
            async stat(value) {
                return { size: 100, isDirectory: () => value === project, isFile: () => [file, library, globalConfig, projectConfig, logFile, reportFile, outputFile].includes(value) };
            },
            async mkdtemp() { return paths.dirname(report); },
            async rm() {},
        };
        const module = { exports: {} };
        vm.runInNewContext(source, {
            module, URLSearchParams, setTimeout, clearTimeout,
            require: name => ({
                vscode, 'node:path': paths, 'node:fs/promises': filesystem, './audit-view': { auditView }, './inspector': inspectorModule,
                './artifact-page': artifactModule,
                'node:util': { promisify }, 'node:os': { tmpdir: () => paths.dirname(report) },
                'node:child_process': { execFile(executable, args, options, callback) {
                    assert.equal(executable, 'rf-explorer');
                    if (args[0] === 'inspect') {
                        lastInspect = args[1];
                        inspectCalls.push(args);
                        if (args[1] === 'config' && args.includes('--create-global')) {
                            Object.assign(configData, { global_exists: true, created: true });
                        }
                        return callback(null);
                    }
                    assert.equal(args.includes('--no-executions'), !args.includes('--export-graphs'));
                    assert.equal(args.includes('--export-html'), false);
                    if (args.includes('--export-graphs')) { graphRuns++; return callback(null); }
                    assert.ok(args.includes('--export-robocop'));
                    auditArgs.push(args);
                    if (failRefresh) {
                        callback(Object.assign(new Error('Executable not found'), { code: 'ENOENT' }));
                        return;
                    }
                    ranRobocop = true;
                    callback(null);
                } },
            })[name],
        });
        module.exports.activate({ subscriptions: [], globalState: {
            get: (key, fallback) => stored[key] ?? fallback,
            async update(key, value) { stored[key] = value; },
        } });
        await handler.handleUri({ path: '/import', query: new URLSearchParams({ report }).toString() });
        assert.equal(imported.length, 1);
        const [[uri, [diagnostic]]] = imported;
        assert.equal(uri.fsPath, file);
        assert.equal(diagnostic.range.start.line, 6);
        assert.equal(diagnostic.range.start.character, 2);
        assert.equal(diagnostic.severity, vscode.DiagnosticSeverity.Warning);
        assert.deepEqual(statusTexts, [
            '$(sync~spin) Importing audit diagnostics\u2026',
            '$(check) RF Explorer: 1 imported',
        ]);
        assert.deepEqual(commands, ['workbench.actions.view.problems']);
        assert.equal(messages.findLast(message => message.type === 'findings').items.length, 1);
        assert.equal(messages.at(-1).title, 'Repository Architecture');
        assert.equal(messages.at(-1).inventory.suites[0].tests[0].name, 'Example Test');
        assert.equal(messages.at(-1).canPickFile, true);
        assert.match(panel.webview.html, /<body data-theme="dark">/);
        // The audit opens on the Inventory; only explicit graph requests switch to the Graph.
        assert.match(panel.webview.html, /id="inventory-tab" type="button" aria-pressed="true"/);
        assert.equal(messages.find(message => message.type === 'graph').select, 'inventory');
        // The scan announces itself from its first message and stops once the graphs are in.
        assert.equal(messages.find(message => message.type === 'graph').loading, true);
        assert.equal(messages.findLast(message => message.type === 'graph').loading, false);
        await onMessage({ type: 'theme', value: 'light' });
        await onMessage({ type: 'theme', value: 'neon' });
        assert.equal(stored['rfExplorer.theme'], 'light');
        await onMessage({ type: 'pickFileGraph' });
        assert.equal(messages.at(-1).title, 'resources/common.resource');
        assert.equal(messages.at(-1).graph.nodes[0].label, 'Shared Keyword');
        // Switching between graphs reuses the last scan; only the refresh button scans again.
        assert.equal(graphRuns, 1);
        await registered.get('rfExplorer.fileGraph')({ scheme: 'file', fsPath: file });
        assert.equal(messages.findLast(message => message.type === 'graph' && message.select).select, 'graph');
        const graph = messages.at(-1);
        assert.equal(graph.title, 'tests/login.robot');
        assert.equal(graph.graph.nodes[0].label, 'Example Test');
        await onMessage({ type: 'openNode', index: 0, version: graph.version });
        assert.deepEqual(opened, [file]);
        await onMessage({ type: 'open', path: library, line: 1040, version: graph.version });
        assert.deepEqual(opened, [file, library]);
        assert.equal(selections.at(-1), 1039);
        await onMessage({ type: 'open', path: unlisted, line: 1, version: graph.version });
        assert.deepEqual(opened, [file, library]);
        assert.equal(errors.length, 1);
        const site = { path: 'tests/login.robot', line: 4, column: 12 };
        await onMessage({ type: 'open', path: library, line: 1040, site, version: graph.version });
        const position = definitionCalls.at(-1)[1];
        assert.deepEqual([position.line, position.character], [3, 11]);
        assert.deepEqual(opened, [file, library, library]);
        definitions = [];
        const noticesBefore = infos.length;
        await onMessage({ type: 'open', path: library, line: 1040, site, version: graph.version });
        assert.equal(opened.length, 4);
        await onMessage({ type: 'open', path: unlisted, line: 1, site, version: graph.version });
        assert.equal(opened.length, 4);
        assert.equal(infos.length, noticesBefore + 1);
        assert.match(infos.at(-1), /RobotCode/);
        await onMessage({ type: 'refreshGraph' });
        await new Promise(resolve => setTimeout(resolve, 50));
        assert.equal(messages.findLast(message => message.type === 'graph').title, 'tests/login.robot');
        assert.equal(graphRuns, 2);
        await onMessage({ type: 'architecture' });
        await new Promise(resolve => setTimeout(resolve, 50));
        assert.equal(messages.findLast(message => message.type === 'graph').title, 'Repository Architecture');
        assert.equal(graphRuns, 2);
        assert.equal(errors.length, 1);

        // Logs and reports preview together inside VS Code; nothing else can be previewed.
        await onMessage({ type: 'previewArtifact', path: 'results/log.html', version: messages.findLast(m => m.type === 'graph').version });
        assert.equal(previews.length, 1);
        assert.equal(previews[0].title, 'Log: results');
        assert.match(previews[0].webview.html, /LOG-DOCUMENT/);
        assert.match(previews[0].webview.html, /REPORT-DOCUMENT/);
        assert.match(previews[0].webview.html, /sandbox="allow-scripts allow-modals allow-downloads"/);
        await onMessage({ type: 'previewArtifact', path: 'results/output.xml', version: messages.findLast(m => m.type === 'graph').version });
        await onMessage({ type: 'previewArtifact', path: 'results/log.html', version: 0 });
        assert.equal(previews.length, 1);
        assert.equal(errors.length, 2);
        errors.pop();
        onSave({ uri: { scheme: 'file', fsPath: file } });
        await failed;
        assert.equal(messages.at(-1).items.length, 1);
        assert.equal(messages.at(-1).status.includes('Previous diagnostics are retained'), true);
        assert.equal(statusTexts.at(-1), '$(warning) RF Explorer: Refresh failed');
        failRefresh = false;
        onSave({ uri: { scheme: 'file', fsPath: file } });
        await refreshed;
        assert.equal(messages.at(-1).items.length, 0);

        textDocuments.push({ isDirty: true, uri: { scheme: 'file', fsPath: file } });
        const errorsBefore = errors.length;
        await onMessage({ type: 'robocop', action: 'fix' });
        assert.equal(errors.length, errorsBefore + 1);
        assert.match(errors.at(-1), /Save your changes first/);
        assert.equal(toolCalls().length, 0);
        textDocuments.length = 0;
        await onMessage({ type: 'robocop', action: 'format' });
        assert.equal(toolCalls().length, 1);
        assert.ok(toolCalls()[0].includes('--action=format'));
        assert.ok(toolCalls()[0].includes(`--path=${project}`));
        assert.equal(toolCalls()[0].some(value => value.startsWith('--config')), false);
        assert.equal(messages.some(message => message.status === 'Running Robocop format...' && message.busy === true), true);
        assert.equal(messages.some(message => /^Robocop format: 1 file changed/.test(message.status) && message.busy === false), true);
        await new Promise(resolve => setTimeout(resolve, 700));
        assert.equal(messages.findLast(message => message.type === 'findings').status, '0 current Robocop findings');

        // Robocop Config: nothing is created without consent, then the personal file is created and opened.
        const openConfig = registered.get('rfExplorer.robocopConfig');
        const openedBefore = opened.length;
        await openConfig();
        assert.equal(configData.global_exists, true);
        assert.equal(opened.length, openedBefore + 1);
        assert.equal(opened.at(-1), globalConfig);
        assert.ok(inspectCalls.some(args => args[1] === 'config' && args.includes('--create-global')));
        // The slow lookups tell the user what is happening.
        assert.deepEqual(progressTitles.filter(title => /configuration/.test(title)), [
            'RF Explorer: Locating the Robocop configuration\u2026',
            'RF Explorer: Creating your personal Robocop configuration\u2026',
        ]);
        // Scans, Robocop runs and refreshes announce themselves too.
        assert.ok(progressTitles.includes('RF Explorer: Scanning the workspace\u2026'));
        assert.ok(progressTitles.includes('RF Explorer: Checking Robocop findings\u2026'));
        assert.ok(progressTitles.includes('RF Explorer: Running Robocop format\u2026'));
        // The personal file now applies to projects without their own config, including format and refresh runs.
        auditArgs.length = 0;
        onSave({ uri: { scheme: 'file', fsPath: file } });
        await new Promise(resolve => setTimeout(resolve, 700));
        assert.equal(auditArgs.length, 1);
        assert.equal(auditArgs[0][auditArgs[0].indexOf('--config') + 1], globalConfig);
        await onMessage({ type: 'robocop', action: 'format' });
        assert.ok(toolCalls().at(-1).includes(`--config=${globalConfig}`));
        await new Promise(resolve => setTimeout(resolve, 700));
        // A project config takes precedence and opens instead of the personal one.
        configData.project = projectConfig;
        await openConfig();
        assert.equal(opened.at(-1), projectConfig);
        // Saving a config file re-checks the findings, and the project config replaces the personal one.
        auditArgs.length = 0;
        onSave({ uri: { scheme: 'file', fsPath: projectConfig } });
        await new Promise(resolve => setTimeout(resolve, 700));
        assert.equal(auditArgs.length, 1);
        assert.equal(auditArgs[0].includes('--config'), false);
        onSave({ uri: { scheme: 'file', fsPath: paths.join(project, 'notes.toml') } });
        await new Promise(resolve => setTimeout(resolve, 700));
        assert.equal(auditArgs.length, 1);
    });
}

test('the webview script is valid JavaScript in both themes', () => {
    for (const mode of ['dark', 'light']) {
        const script = auditView(mode).match(/<script>([\s\S]+)<\/script>/)[1];
        assert.doesNotThrow(() => new vm.Script(script));
    }
});
