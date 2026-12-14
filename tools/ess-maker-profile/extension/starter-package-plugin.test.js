// Copyright (c) Microsoft Corporation.
// Licensed under the MIT License.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { activate, readStatus } = require('./starter-package-plugin');

function fixture(t, { trusted = true } = {}) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ess-plugin-gate-'));
    for (const file of ['scripts/mcp_config.py', '.vscode/mcp.defaults.json', 'plugins/starter-package-upgrades/plugin.json']) {
        fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
        fs.writeFileSync(path.join(root, file), '{}');
    }
    fs.mkdirSync(path.join(root, 'src', 'skills'), { recursive: true });
    const states = [];
    const warnings = [];
    const changes = [];
    let onTrust;
    const subscription = { dispose() {} };
    const vscode = {
        version: '1.150.0',
        commands: { async executeCommand(name, key, value) {
            assert.equal(name, 'setContext');
            assert.equal(key, 'essMaker.starterPackagePluginReady');
            states.push(value);
        } },
        window: {
            createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
            showWarningMessage: async message => warnings.push(message),
        },
        RelativePattern: class {},
        workspace: {
            isTrusted: trusted,
            workspaceFolders: [{ uri: { fsPath: root } }],
            onDidGrantWorkspaceTrust(fn) { onTrust = fn; return subscription; },
            onDidChangeWorkspaceFolders(fn) { changes.push(fn); return subscription; },
            createFileSystemWatcher() {
                return {
                    onDidChange(fn) { changes.push(fn); return subscription; },
                    onDidCreate: () => subscription,
                    onDidDelete: () => subscription,
                    dispose() {},
                };
            },
        },
    };
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    return { root, vscode, states, warnings, changes, context: { extensionPath: root }, grantTrust: () => onTrust() };
}

test('native contribution stays closed until the readiness probe resolves', async t => {
    const f = fixture(t);
    let resolve;
    const pending = new Promise(done => { resolve = done; });
    const gate = activate(f.vscode, f.context, () => pending);
    await new Promise(setImmediate);
    assert.deepEqual(f.states, [false]);
    resolve({ status: 'ready', message: 'Clear.' });
    await gate.ready;
    assert.deepEqual(f.states, [false, true]);
    gate.dispose();
});

for (const status of ['blocked', 'disabled']) {
    test(`${status} override result never exposes the plugin`, async t => {
        const f = fixture(t);
        const gate = activate(f.vscode, f.context, async () => ({ status, message: 'Held.' }));
        await gate.ready;
        assert.deepEqual(f.states, [false]);
        assert.equal(f.warnings.length, status === 'blocked' ? 1 : 0);
        gate.dispose();
    });
}

test('a settings change while probing cannot enable the plugin', async t => {
    const f = fixture(t);
    let resolve;
    const gate = activate(f.vscode, f.context, () => new Promise(done => { resolve = done; }));
    await new Promise(setImmediate);
    f.changes.at(-1)();
    resolve({ status: 'ready', message: 'Clear.' });
    await gate.ready;
    assert.ok(f.states.every(value => value === false));
    gate.dispose();
});

test('a later settings change closes the gate until window reload', async t => {
    const f = fixture(t);
    let probes = 0;
    const gate = activate(f.vscode, f.context, async () => {
        probes++;
        return { status: 'ready', message: 'Clear.' };
    });
    await gate.ready;
    f.changes.at(-1)();
    await new Promise(setImmediate);
    assert.equal(f.states.at(-1), false);
    assert.equal(probes, 1);
    gate.dispose();
});

test('untrusted workspaces do not execute a probe; granting trust runs it once', async t => {
    const f = fixture(t, { trusted: false });
    let probes = 0;
    const gate = activate(f.vscode, f.context, async () => {
        probes++;
        return { status: 'ready', message: 'Clear.' };
    });
    await gate.ready;
    assert.equal(probes, 0);
    f.vscode.workspace.isTrusted = true;
    await f.grantTrust();
    assert.equal(probes, 1);
    assert.equal(f.states.at(-1), true);
    gate.dispose();
});

test('readiness failure is visible and never treated as success', async t => {
    const f = fixture(t);
    const gate = activate(f.vscode, f.context, async () => { throw new Error('Cannot read settings.'); });
    await gate.ready;
    assert.deepEqual(f.states, [false]);
    assert.match(f.warnings[0], /Cannot read settings/);
    gate.dispose();
});

test('unsupported hosts and unrelated workspaces never execute a probe', async t => {
    const f = fixture(t);
    f.vscode.version = '1.149.0';
    let probes = 0;
    const probe = async () => { probes++; return { status: 'ready', message: 'Clear.' }; };
    const old = activate(f.vscode, f.context, probe);
    await old.ready;
    assert.equal(probes, 0);
    old.dispose();
    f.vscode.version = '1.150.0';
    f.vscode.workspace.workspaceFolders = [];
    const unrelated = activate(f.vscode, f.context, probe);
    await unrelated.ready;
    assert.equal(probes, 0);
    unrelated.dispose();
});

function settingsFixture(t, files) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ess-plugin-settings-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    for (const [name, text] of Object.entries(files)) {
        fs.mkdirSync(path.join(root, '.github', 'copilot'), { recursive: true });
        fs.writeFileSync(path.join(root, '.github', 'copilot', name), text);
    }
    return root;
}

const KEY = 'ess-starter-package-upgrades@ess-maker-plugins';

test('the shipped workspace default (marketplace copy off) is ready', async t => {
    const root = settingsFixture(t, { 'settings.json': JSON.stringify({ enabledPlugins: { [KEY]: false } }) });
    assert.equal((await readStatus(root)).status, 'ready');
    assert.equal((await readStatus(settingsFixture(t, {}))).status, 'ready');
});

for (const [enabled, status] of [[false, 'disabled'], [true, 'blocked']]) {
    test(`a local ${enabled} override reports ${status} without changing the file`, async t => {
        const text = JSON.stringify({ enabledPlugins: { [KEY]: enabled }, custom: 'keep' });
        const root = settingsFixture(t, { 'settings.local.json': text });
        assert.equal((await readStatus(root)).status, status);
        assert.equal(fs.readFileSync(path.join(root, '.github', 'copilot', 'settings.local.json'), 'utf8'), text);
    });
}

test('an explicitly enabled shared marketplace copy blocks the bundled copy', async t => {
    const root = settingsFixture(t, { 'settings.json': JSON.stringify({ enabledPlugins: { [KEY]: true } }) });
    assert.equal((await readStatus(root)).status, 'blocked');
});

for (const [text, reason] of [['not JSON', /not valid JSON/], ['{"enabledPlugins": []}', /must be a JSON object/]]) {
    test(`invalid settings (${reason.source}) block instead of enabling`, async t => {
        const result = await readStatus(settingsFixture(t, { 'settings.local.json': text }));
        assert.equal(result.status, 'blocked');
        assert.match(result.message, reason);
    });
}