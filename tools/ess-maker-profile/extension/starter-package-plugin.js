// Copyright (c) Microsoft Corporation.
// Licensed under the MIT License.

const fs = require('fs');
const path = require('path');

const READY_CONTEXT = 'essMaker.starterPackagePluginReady';
const PLUGIN_KEY = 'ess-starter-package-upgrades@ess-maker-plugins';

// Reads only the workspace plugin preferences. A local opt-out wins; an
// explicitly enabled marketplace copy would duplicate the bundled server.
async function readStatus(root) {
    for (const name of ['settings.local.json', 'settings.json']) {
        const file = path.join(root, '.github', 'copilot', name);
        let text;
        try {
            text = await fs.promises.readFile(file, 'utf8');
        } catch (error) {
            if (error.code === 'ENOENT') continue;
            return { status: 'blocked', message: `.github/copilot/${name} could not be read: ${error.message}` };
        }
        let settings;
        try {
            settings = JSON.parse(text);
        } catch (error) {
            return { status: 'blocked', message: `.github/copilot/${name} is not valid JSON: ${error.message}` };
        }
        const plugins = settings && typeof settings === 'object' && !Array.isArray(settings)
            ? settings.enabledPlugins ?? {}
            : null;
        if (!plugins || typeof plugins !== 'object' || Array.isArray(plugins)) {
            return { status: 'blocked', message: `.github/copilot/${name}: 'enabledPlugins' must be a JSON object.` };
        }
        const enabled = plugins[PLUGIN_KEY];
        if (name === 'settings.local.json' && enabled === false) {
            return { status: 'disabled', message: 'Starter package upgrades are disabled by your local override.' };
        }
        if (enabled === true) {
            return {
                status: 'blocked',
                message: 'A marketplace copy is explicitly enabled. Do not run it alongside the Maker Profile copy. '
                    + 'Resolve that override and reload the window; no personal settings were changed.',
            };
        }
    }
    return { status: 'ready', message: 'No plugin override blocks the bundled copy.' };
}


function activate(vscode, context, probe = readStatus) {
    const output = vscode.window.createOutputChannel('ESS Starter Package Upgrades');
    const subscriptions = [output];
    let disposed = false;
    let started = false;
    let invalidated = false;
    const setReady = value => vscode.commands.executeCommand('setContext', READY_CONTEXT, value);
    const report = message => {
        output.appendLine(message);
        void vscode.window.showWarningMessage(`Starter package upgrades: ${message}`);
    };
    const disableUntilReload = () => {
        invalidated = true;
        void setReady(false).catch(error => output.appendLine(`Could not clear plugin readiness: ${error.message}`));
        output.appendLine('Plugin settings changed. Reload the window to recheck; the plugin remains gated.');
    };
    const initialize = async () => {
        await setReady(false);
        if (disposed || started || !vscode.workspace.isTrusted) return;
        const folders = vscode.workspace.workspaceFolders || [];
        if (folders.length !== 1) return;
        const root = folders[0].uri.fsPath;
        if (!fs.existsSync(path.join(root, 'scripts', 'mcp_config.py')) ||
            !fs.existsSync(path.join(root, '.vscode', 'mcp.defaults.json')) ||
            !fs.existsSync(path.join(root, 'src', 'skills'))) return;
        started = true;
        const [major, minor] = vscode.version.split('.').map(Number);
        if (major < 1 || (major === 1 && minor < 150)) {
            report('Automatic plugin contribution requires VS Code 1.150 or newer.');
            return;
        }
        if (!fs.existsSync(path.join(context.extensionPath, 'plugins', 'starter-package-upgrades', 'plugin.json'))) {
            report('The installed Maker Profile is missing its plugin package. Reinstall the current VSIX.');
            return;
        }
        // A settings change closes the gate for this window rather than
        // hot-switching between the bundled and an explicitly enabled copy.
        const watcher = vscode.workspace.createFileSystemWatcher(
            new vscode.RelativePattern(folders[0], '.github/copilot/settings*.json'));
        subscriptions.push(watcher, watcher.onDidChange(disableUntilReload),
            watcher.onDidCreate(disableUntilReload), watcher.onDidDelete(disableUntilReload));
        const result = await probe(root);
        if (disposed || invalidated || !vscode.workspace.isTrusted) return;
        output.appendLine(`${result.status}: ${result.message}`);
        if (result.status === 'ready') {
            await setReady(true);
        } else if (result.status === 'blocked') {
            report(result.message);
        }
    };
    const run = () => initialize().catch(error => {
        if (!disposed) report(`Readiness could not be verified: ${error.message}`);
    });
    subscriptions.push(
        vscode.workspace.onDidGrantWorkspaceTrust(run),
        vscode.workspace.onDidChangeWorkspaceFolders(disableUntilReload),
    );
    const ready = run();
    return {
        ready,
        dispose() {
            disposed = true;
            invalidated = true;
            void setReady(false).catch(error => console.error(`Could not clear plugin readiness: ${error.message}`));
            for (const subscription of subscriptions) subscription.dispose();
        },
    };
}

module.exports = { activate, readStatus };
