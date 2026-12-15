'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { createInspector } = require('./inspector');

async function setup(responses, { typed, memento, folders = [], settings = {}, choose } = {}) {
    const storagePath = await fs.mkdtemp(path.join(os.tmpdir(), 'rf-inspector-test-'));
    const posted = [];
    const calls = [];
    const errors = [];
    const opened = [];
    const external = [];
    const copied = [];
    const infos = [];
    const progress = [];
    const changes = [];
    const vscode = {
        workspace: {
            isTrusted: true,
            workspaceFolders: folders.map(fsPath => ({ uri: { scheme: 'file', fsPath } })),
            getConfiguration: () => ({ get: (key, fallback) => settings[key] ?? fallback }),
        },
        window: {
            showErrorMessage: async message => { errors.push(message); },
            showInformationMessage: async (message, ...actions) => { infos.push(message); return actions.includes('Open report') ? choose : undefined; },
            withProgress: async (options, task) => { progress.push([options.location, options.title]); return task(); },
            showTextDocument: async (uri, options) => { opened.push([uri.fsPath, options.selection?.start.line]); },
            showInputBox: async () => typed,
        },
        env: {
            openExternal: async uri => { external.push(uri.fsPath ?? uri.href); },
            clipboard: { writeText: async text => { copied.push(text); } },
        },
        Uri: { file: fsPath => ({ fsPath }), parse: href => ({ href }) },
        Range: class { constructor(line) { this.start = { line }; } },
        ProgressLocation: { Window: 10 },
        ViewColumn: { Beside: 2 },
    };
    const execute = async (executable, args, options) => {
        calls.push({ executable, args, options });
        const output = args[args.indexOf('--output') + 1];
        const respond = responses[args[1]];
        const result = await respond(args, options);
        await fs.writeFile(output, JSON.stringify(result.file ?? { ok: true, data: result }));
        if (result.fail) throw Object.assign(new Error('exit 1'), { code: 1 });
    };
    const inspector = createInspector({ vscode, fs, path, os, execute, storagePath, memento, post: message => posted.push(message),
        onInterpreterChange: target => changes.push(target) });
    return { inspector, posted, calls, errors, opened, external, copied, infos, progress, changes, storagePath,
        cleanup: () => fs.rm(storagePath, { recursive: true, force: true }) };
}

test('environment is scanned once, trimmed, cached and refreshed on demand', async () => {
    const context = await setup({
        environment: () => ({ python_version: '3.12.1', packages: [], robot: [['BuiltIn', 3]], python: ['os', 'json'] }),
    });
    try {
        await context.inspector.handle({ type: 'environment' });
        await context.inspector.handle({ type: 'environment' });
        assert.equal(context.calls.length, 1);
        assert.deepEqual(context.posted.map(message => message.state), ['loading', 'ready', 'ready']);
        const data = context.posted.at(-1).data;
        assert.equal(data.python_modules, 2);
        assert.equal('python' in data, false);
        await context.inspector.handle({ type: 'environment', refresh: true });
        assert.equal(context.calls.length, 2);
    } finally {
        await context.cleanup();
    }
});

test('library documentation exposes libdoc and only the sources the inspection reported', async () => {
    const reported = path.join(os.tmpdir(), 'site-packages', 'Collections.py');
    const context = await setup({
        library: async args => {
            const folder = args.find(value => value.startsWith('--libdoc-dir=')).slice('--libdoc-dir='.length);
            await fs.writeFile(path.join(folder, 'library-libdoc.html'), '<html></html>');
            return {
                name: 'Collections', version: '7.0', scope: 'GLOBAL', doc_html: '<p>Docs</p>', source: reported, line: 20,
                libdoc_artifact: 'library-libdoc.html',
                entries: [{ name: 'Append To List', args: ['list_', '*values'], doc: 'plain', doc_html: '<p>Append</p>', source: reported, line: 50 }],
            };
        },
    });
    try {
        await context.inspector.handle({ type: 'library', name: 'Collections' });
        assert.ok(context.calls[0].args.includes('--name=Collections'));
        const { data } = context.posted.at(-1);
        assert.equal(data.entries[0].doc, undefined);
        await context.inspector.handle({ type: 'openSource', path: reported, line: 50 });
        assert.deepEqual(context.opened, [[reported, 49]]);
        await context.inspector.handle({ type: 'openSource', path: path.join(os.tmpdir(), 'other.py'), line: 1 });
        assert.equal(context.opened.length, 1);
        assert.equal(context.errors.length, 1);
        await context.inspector.handle({ type: 'openLibdoc', name: 'Collections' });
        assert.match(context.external[0], /library-libdoc\.html$/);
    } finally {
        await context.cleanup();
    }
});

test('keyword search results open the keyword source after inspecting its library once', async () => {
    const reported = path.join(os.tmpdir(), 'site-packages', 'Collections.py');
    const context = await setup({
        library: () => ({
            name: 'Collections', version: '7.0', scope: 'GLOBAL', doc_html: '', source: reported, line: 20,
            entries: [
                { name: 'Append To List', args: [], doc_html: '', source: reported, line: 50 },
                { name: 'No Source', args: [], doc_html: '' },
            ],
        }),
    });
    try {
        await context.inspector.handle({ type: 'openKeywordSource', library: 'Collections', name: 'Append To List' });
        assert.deepEqual(context.opened, [[reported, 49]]);
        assert.equal(context.calls[0].args.some(value => value.startsWith('--libdoc-dir')), false);
        await context.inspector.handle({ type: 'openKeywordSource', library: 'Collections', name: 'Append To List' });
        assert.equal(context.calls.length, 1);
        await context.inspector.handle({ type: 'openKeywordSource', library: 'Collections', name: 'No Source' });
        await context.inspector.handle({ type: 'openKeywordSource', library: '--output=x', name: 'Append To List' });
        assert.equal(context.opened.length, 2);
        assert.equal(context.errors.length, 2);
    } finally {
        await context.cleanup();
    }
});

test('package details are cached, expose only their own links and can be copied', async () => {
    const context = await setup({
        package: () => ({
            name: 'robotframework', version: '7.4.1', summary: 'Generic automation framework',
            homepage: 'https://robotframework.org', project_urls: ['Source, https://github.com/robotframework/robotframework', 'Odd, javascript:alert(1)'],
            requires: [], required_by: ['robotframework-robocop'], modules: ['robot'], location: 'x', installer: 'pip',
        }),
        environment: () => ({ python_version: '3', packages: [], robot: [], python: [] }),
    });
    try {
        await context.inspector.handle({ type: 'package', name: 'robotframework' });
        await context.inspector.handle({ type: 'package', name: 'robotframework' });
        assert.equal(context.calls.length, 1);
        assert.ok(context.calls[0].args.includes('--name=robotframework'));
        assert.deepEqual(context.posted.filter(message => message.kind === 'package').map(message => message.state),
            ['loading', 'ready', 'ready']);
        await context.inspector.handle({ type: 'openLink', url: 'https://robotframework.org' });
        await context.inspector.handle({ type: 'openLink', url: 'https://github.com/robotframework/robotframework' });
        assert.deepEqual(context.external, ['https://robotframework.org/', 'https://github.com/robotframework/robotframework']);
        await context.inspector.handle({ type: 'openLink', url: 'https://example.test/other' });
        await context.inspector.handle({ type: 'openLink', url: 'javascript:alert(1)' });
        assert.equal(context.external.length, 2);
        assert.equal(context.errors.length, 2);
        await context.inspector.handle({ type: 'copyText', text: 'robotframework==7.4.1' });
        assert.deepEqual(context.copied, ['robotframework==7.4.1']);
        await context.inspector.handle({ type: 'environment', refresh: true });
        await context.inspector.handle({ type: 'package', name: 'robotframework' });
        assert.equal(context.calls.length, 3);
        await context.inspector.handle({ type: 'package', name: '--output=x' });
        assert.equal(context.calls.length, 3);
    } finally {
        await context.cleanup();
    }
});

test('library names cannot become command-line options', async () => {
    const context = await setup({});
    try {
        await context.inspector.handle({ type: 'library', name: '--output=/tmp/x' });
        assert.equal(context.calls.length, 0);
        assert.equal(context.posted.at(-1).state, 'error');
    } finally {
        await context.cleanup();
    }
});

test('inspection failures report the reason or an unsupported installation', async () => {
    const context = await setup({
        search: () => ({ fail: true, file: { ok: false, error: 'missing ), unterminated subpattern' } }),
        sbom: () => { throw Object.assign(new Error('invalid choice'), { code: 2, stderr: 'invalid choice: inspect' }); },
    });
    try {
        await context.inspector.handle({ type: 'searchKeywords', pattern: '(' });
        assert.match(context.posted.at(-1).error, /unterminated subpattern/);
        await context.inspector.handle({ type: 'searchKeywords', pattern: '' });
        assert.equal(context.calls.length, 1);
        await context.inspector.handle({ type: 'sbom', vulnerabilities: false });
        assert.match(context.posted.at(-1).error, /supports "inspect sbom"/);
    } finally {
        await context.cleanup();
    }
});

test('SBOM runs only request the vulnerability audit when asked and opens its reports', async () => {
    const context = await setup({
        sbom: args => {
            const folder = args.find(value => value.startsWith('--output-dir=')).slice('--output-dir='.length);
            return Promise.all(['sbom-report.html', 'sbom.cdx.json'].map(name => fs.writeFile(path.join(folder, name), '{}')))
                .then(() => ({ components: 2, relationships: 1, audited: args.includes('--vulnerabilities'),
                    artifacts: ['sbom-report.html', 'sbom.cdx.json'], interpreter: 'python' }));
        },
    });
    try {
        await context.inspector.handle({ type: 'sbom', vulnerabilities: false });
        assert.equal(context.calls[0].args.includes('--vulnerabilities'), false);
        await context.inspector.handle({ type: 'sbom', vulnerabilities: true, library: 'robotframework' });
        assert.ok(context.calls[1].args.includes('--vulnerabilities'));
        assert.ok(context.calls[1].args.includes('--library=robotframework'));
        await context.inspector.handle({ type: 'openArtifact', name: 'sbom-report.html' });
        await context.inspector.handle({ type: 'openArtifact', name: 'sbom.cdx.json' });
        await context.inspector.handle({ type: 'openArtifact', name: '../secret.txt' });
        assert.match(context.external[0], /sbom-report\.html$/);
        assert.match(context.opened[0][0], /sbom\.cdx\.json$/);
        assert.equal(context.errors.length, 1);
    } finally {
        await context.cleanup();
    }
});

test('long inspections show their progress and the SBOM announces itself with a way to open its report', async () => {
    const context = await setup({
        environment: () => ({ python_version: '3.12', packages: [], robot: [], python: [] }),
        sbom: args => {
            const folder = args.find(value => value.startsWith('--output-dir=')).slice('--output-dir='.length);
            return fs.writeFile(path.join(folder, 'sbom-report.html'), '<html></html>')
                .then(() => ({ components: 12, relationships: 3, audited: true, affected: 1, advisories: 2,
                    artifacts: ['sbom-report.html'], interpreter: 'python' }));
        },
    }, { choose: 'Open report' });
    try {
        await context.inspector.handle({ type: 'environment' });
        await context.inspector.handle({ type: 'sbom', vulnerabilities: true });
        await new Promise(resolve => setTimeout(resolve, 20));
        assert.deepEqual(context.progress, [
            [10, 'RF Explorer: Scanning the Python environment\u2026'],
            [10, 'RF Explorer: Generating the SBOM\u2026'],
        ]);
        assert.deepEqual(context.infos, ['RF Explorer: SBOM generated (12 components, 1 affected package).']);
        assert.match(context.external.at(-1), /sbom-report\.html$/);
    } finally {
        await context.cleanup();
    }
});

test('the inspected interpreter is chosen from detected ones or browsed, remembered, and passed to every inspection', async () => {
    const server = { path: 'C:/py/python.exe', name: 'Server', kind: 'server', server: true, python_version: '3.12.1', robot_version: '7.0' };
    const venv = { path: 'C:/envs/web/Scripts/python.exe', name: 'web', kind: 'venv', server: false, python_version: '3.11.4', robot_version: null };
    const browsed = { path: 'C:/envs/other/Scripts/python.exe', name: 'other', kind: 'venv', server: false, python_version: '3.10.0', robot_version: '6.1' };
    const stored = [];
    const memento = { get: () => undefined, update: async (key, value) => { stored.push([key, value]); } };
    const context = await setup({
        interpreters: () => ({ interpreters: [server, venv] }),
        interpreter: args => (args.includes(`--path=${path.join('C:/envs/other')}`) ? browsed : Promise.reject(new Error('unexpected'))),
        environment: () => ({ python_version: '3.11.4', packages: [], robot: [], python: [] }),
        package: () => ({ name: 'pip' }),
        sbom: () => ({ artifacts: [] }),
    }, { typed: `  "${path.join('C:/envs/other')}"  `, memento });
    try {
        await context.inspector.handle({ type: 'interpreters' });
        assert.equal(context.posted.at(-1).data.selected, '');
        await context.inspector.handle({ type: 'environment' });
        assert.equal(context.calls.at(-1).args.some(value => value.startsWith('--target')), false);

        await context.inspector.handle({ type: 'selectInterpreter', path: venv.path });
        assert.equal(context.posted.at(-1).data.changed, true);
        assert.deepEqual(stored.at(-1), ['rfExplorer.interpreter', venv]);
        await context.inspector.handle({ type: 'environment' });
        assert.ok(context.calls.at(-1).args.includes(`--target=${venv.path}`));
        await context.inspector.handle({ type: 'package', name: 'pip' });
        assert.ok(context.calls.at(-1).args.includes(`--target=${venv.path}`));
        await context.inspector.handle({ type: 'sbom' });
        assert.ok(context.calls.at(-1).args.includes(`--target=${venv.path}`));

        await context.inspector.handle({ type: 'selectInterpreter', path: 'C:/anything/else/python.exe' });
        assert.equal(context.errors.length, 1);
        await context.inspector.handle({ type: 'selectInterpreter', path: '--help' });
        assert.equal(context.errors.length, 2);

        await context.inspector.handle({ type: 'enterInterpreter' });
        const last = context.posted.at(-1);
        assert.deepEqual([last.data.selected, last.data.changed, last.data.list.length], [browsed.path, true, 3]);
        assert.deepEqual(stored.filter(entry => entry[0] === 'rfExplorer.recentInterpreters').at(-1)[1], [browsed]);

        await context.inspector.handle({ type: 'selectInterpreter', path: '' });
        assert.equal(stored.at(-1)[1], undefined);
        // Changing the interpreter tells the host so the workspace scan can be redone with it.
        assert.deepEqual(context.changes, [venv.path, browsed.path, '']);
        assert.equal(context.inspector.target(), '');
        await context.inspector.handle({ type: 'environment' });
        assert.equal(context.calls.at(-1).args.some(value => value.startsWith('--target')), false);
    } finally {
        await context.cleanup();
    }
});

test('a remembered interpreter is used from the first scan and changing it drops the cached scan', async () => {
    const remembered = { path: 'C:/envs/web/Scripts/python.exe', name: 'web', kind: 'venv', server: false };
    const other = { path: 'C:/envs/old/Scripts/python.exe', name: 'old', kind: 'venv', server: false };
    const context = await setup({
        environment: () => ({ python_version: '3.11.4', packages: [], robot: [], python: [] }),
        interpreters: () => ({ interpreters: [] }),
    }, { memento: { get: key => (key === 'rfExplorer.interpreter' ? remembered : key === 'rfExplorer.recentInterpreters' ? [other] : undefined), update: async () => {} } });
    try {
        await context.inspector.handle({ type: 'environment' });
        assert.ok(context.calls[0].args.includes(`--target=${remembered.path}`));
        await context.inspector.handle({ type: 'interpreters' });
        assert.deepEqual(context.posted.at(-1).data.list.map(item => item.path), [other.path, remembered.path]);
        await context.inspector.handle({ type: 'selectInterpreter', path: '' });
        await context.inspector.handle({ type: 'environment' });
        assert.equal(context.calls.filter(call => call.args[1] === 'environment').length, 2);
    } finally {
        await context.cleanup();
    }
});

test('virtual environments are searched in the workspace and the configured folders, like the web application', async () => {
    const workspace = path.resolve('project-a');
    const extra = path.resolve('shared-envs');
    const context = await setup({ interpreters: () => ({ interpreters: [] }) },
        { folders: [workspace], settings: { interpreterFolders: [extra, 'relative/folder', 42] } });
    try {
        await context.inspector.handle({ type: 'interpreters' });
        const roots = context.calls[0].options.env.RF_EXPLORER_INTERPRETER_ROOTS.split(path.delimiter);
        assert.deepEqual(roots.slice(-2), [workspace, extra]);
        assert.equal(roots.includes('relative/folder'), false);
        await context.inspector.handle({ type: 'environment' });
        assert.equal('env' in context.calls[1].options, false);
    } finally {
        await context.cleanup();
    }
});

test('cancelling a search stops it and ignores its late result', async () => {
    let release;
    const context = await setup({
        search: () => new Promise(resolve => { release = () => resolve({ entries: [], total: 0 }); }),
    });
    try {
        const pending = context.inspector.handle({ type: 'searchKeywords', pattern: 'Log' });
        while (!release) await new Promise(resolve => setTimeout(resolve, 5));
        await context.inspector.handle({ type: 'cancel', kind: 'search' });
        release();
        await pending;
        assert.deepEqual(context.posted.map(message => message.state), ['loading', 'idle']);
    } finally {
        await context.cleanup();
    }
});

test('messages for other features are not handled', async () => {
    const context = await setup({});
    try {
        assert.equal(context.inspector.handle({ type: 'open' }), false);
        assert.equal(context.inspector.handle({ type: 'constructor' }), false);
        assert.equal(context.inspector.handle(undefined), false);
    } finally {
        await context.cleanup();
    }
});
