// Unit tests for extension.js pure logic (no VS Code dependency needed).
// Run with: node extension.test.js

const assert = require('assert');
const fs = require('fs');
const path = require('path');

// --- Extract testable constants and functions from extension.js ---
// We parse the source to avoid requiring vscode.
const src = fs.readFileSync(path.join(__dirname, 'extension.js'), 'utf8');

// Extract ACTIONS array
const actionsMatch = src.match(/const ACTIONS = (\[[\s\S]*?\]);/);
if (!actionsMatch) throw new Error('Could not find ACTIONS in extension.js');
const ACTIONS = eval(actionsMatch[1]);

const customizationMatch = src.match(/const CUSTOMIZATION_ITEMS = (\[[\s\S]*?\]);/);
if (!customizationMatch) throw new Error('Could not find CUSTOMIZATION_ITEMS in extension.js');
const CUSTOMIZATION_ITEMS = eval(customizationMatch[1]);

function createCustomizationProvider(completed) {
    const vscode = {
        EventEmitter: class {
            constructor() { this.event = () => {}; }
            fire() {}
        },
        TreeItem: class {
            constructor(label) { this.label = label; }
        },
        TreeItemCollapsibleState: { None: 0 },
        MarkdownString: class {
            constructor(value) { this.value = value; }
        },
        ThemeIcon: class {
            constructor(id) { this.id = id; }
        },
    };
    const providerMatch = src.match(/class CustomizationTreeProvider \{[\s\S]*?\n\}/);
    if (!providerMatch) throw new Error('Could not find CustomizationTreeProvider in extension.js');
    const Provider = eval(`(${providerMatch[0]})`);
    return new Provider({ globalState: { get: () => completed } });
}

// Extract CHAT_ONLY_LAYOUT
const layoutMatch = src.match(/const CHAT_ONLY_LAYOUT = (\{[\s\S]*?\});/);
if (!layoutMatch) throw new Error('Could not find CHAT_ONLY_LAYOUT in extension.js');
const CHAT_ONLY_LAYOUT = eval(`(${layoutMatch[1]})`);

// Extract actionState function
const actionStateFn = src.match(/function actionState\(action, completed\) \{[\s\S]*?return \{[^}]+\};\s*\}/);
if (!actionStateFn) throw new Error('Could not find actionState in extension.js');
const actionState = eval(`(${actionStateFn[0].replace('function actionState', 'function')})`);

// Extract the auto-update pure helpers. They are self-contained (no vscode)
// so we pull their source out of extension.js and eval them together in one
// scope (extensionIsStale calls compareVersions).
function _extractFn(name) {
    const re = new RegExp(`function ${name}\\([\\s\\S]*?\\n\\}`, 'm');
    const m = src.match(re);
    if (!m) throw new Error(`Could not find ${name} in extension.js`);
    return m[0];
}
const _updateHelpersSrc = [
    'parseLsRemoteSha', 'localIsBehind', 'compareVersions',
    'extensionIsStale', 'classifyPullError', 'parseCommitCount', 'formatUpdateMessage',
].map(_extractFn).join('\n\n');
const { parseLsRemoteSha, localIsBehind, compareVersions, extensionIsStale, classifyPullError, parseCommitCount, formatUpdateMessage } =
    eval(`(function () { ${_updateHelpersSrc}\n return { parseLsRemoteSha, localIsBehind, compareVersions, extensionIsStale, classifyPullError, parseCommitCount, formatUpdateMessage }; })()`);

// --- Tests ---

let passed = 0;
let failed = 0;

function test(name, fn) {
    try {
        fn();
        passed++;
        console.log(`  ✓ ${name}`);
    } catch (e) {
        failed++;
        console.log(`  ✗ ${name}`);
        console.log(`    ${e.message}`);
    }
}

console.log('ACTIONS structure:');

test('has 9 actions', () => {
    assert.strictEqual(ACTIONS.length, 9);
});

test('every action has required fields', () => {
    for (const a of ACTIONS) {
        assert.ok(a.id, `missing id`);
        assert.ok(a.icon, `missing icon for ${a.id}`);
        assert.ok(a.label, `missing label for ${a.id}`);
        assert.ok(a.sub, `missing sub for ${a.id}`);
        assert.ok(a.query, `missing query for ${a.id}`);
        assert.ok(Array.isArray(a.requires), `requires not array for ${a.id}`);
    }
});

test('landing-page action sends the slash command', () => {
    const landingPage = ACTIONS.find(a => a.id === 'landingPage');
    assert.strictEqual(landingPage.label, 'Customize landing page');
    assert.strictEqual(landingPage.query, '/landing-page');
    assert.deepStrictEqual(landingPage.requires, ['setup']);
});

test('announcements action sends the skill-triggering query', () => {
    const announcements = ACTIONS.find(a => a.id === 'announcements');
    assert.strictEqual(announcements.label, 'Post an announcement');
    assert.strictEqual(announcements.query, 'Create an organization announcement');
    assert.strictEqual(announcements.sub, 'Reach audiences in the selected agent');
    assert.deepStrictEqual(announcements.requires, ['setup']);
});

test('announcement tutorial explains agent scope without tenant-wide promises', () => {
    assert.ok(src.includes('<strong>Agent-scoped</strong>'));
    assert.ok(src.includes('100-current/50-archived'));
    assert.ok(!src.includes('shared by every ESS agent'));
    assert.ok(!src.includes('Reach your whole organization'));
    assert.ok(src.includes('Audiences (optional)'));
    assert.ok(src.includes('all users of this agent'));
});

test('topic actions send explicit intent to the normal authoring owners', () => {
    const create = ACTIONS.find(a => a.id === 'create');
    const update = ACTIONS.find(a => a.id === 'update');
    assert.strictEqual(create.label, 'Create a topic');
    assert.strictEqual(update.label, 'Update a topic');
    assert.strictEqual(create.query, 'Create a topic');
    assert.strictEqual(update.query, 'Update a topic');
});

test('landing-page action is last, immediately after push', () => {
    assert.deepStrictEqual(ACTIONS.slice(-2).map(action => action.id), ['push', 'landingPage']);
});

test('setup has no requirements', () => {
    const setup = ACTIONS.find(a => a.id === 'setup');
    assert.deepStrictEqual(setup.requires, []);
});

test('evaluate and push require setup', () => {
    const evaluate = ACTIONS.find(a => a.id === 'evaluate');
    const push = ACTIONS.find(a => a.id === 'push');
    assert.ok(evaluate.requires.includes('setup'));
    assert.ok(push.requires.includes('setup'));
});

test('all requires reference valid action ids', () => {
    const ids = new Set(ACTIONS.map(a => a.id));
    for (const a of ACTIONS) {
        for (const r of a.requires) {
            assert.ok(ids.has(r), `${a.id} requires "${r}" which is not a valid action id`);
        }
    }
});

test('no duplicate action ids', () => {
    const ids = ACTIONS.map(a => a.id);
    assert.strictEqual(ids.length, new Set(ids).size);
});

test('landing-page tutorial offers only supported settings', () => {
    const getTutorialHtml = eval(`(${_extractFn('getTutorialHtml')})`);
    const section = getTutorialHtml().match(/<section id="landing-page">([\s\S]*?)<\/section>/);
    assert.ok(section, 'landing-page tutorial section is missing');
    assert.deepStrictEqual(
        [...section[1].matchAll(/<li><strong>([^<]+)<\/strong>/g)].map(match => match[1]),
        ['Categorized starter prompts', 'Accent colors', 'Quick links', 'Stay up to date'],
    );
    assert.doesNotMatch(section[1], /quick access|isQuickAccessEnabled/i);
});

console.log('\nCustomization tree:');

test('customization order matches every action after setup', () => {
    assert.deepStrictEqual(
        CUSTOMIZATION_ITEMS.map(item => item.id),
        ACTIONS.filter(action => action.id !== 'setup').map(action => action.id),
    );
});

test('rendered landing-page action is last, immediately after push', () => {
    const items = createCustomizationProvider([]).getChildren();
    assert.deepStrictEqual(items.slice(-2).map(item => item.label), [
        'Push to Copilot Studio', 'Customize landing page',
    ]);
    const landingPage = ACTIONS.find(action => action.id === 'landingPage');
    assert.strictEqual(items.at(-1).command.command, `essMaker.run_${landingPage.id}`);
    assert.strictEqual(landingPage.query, '/landing-page');
});

test('customization actions stay clickable before and after setup', () => {
    for (const completed of [[], ['setup']]) {
        const items = createCustomizationProvider(completed).getChildren();
        assert.strictEqual(items.length, CUSTOMIZATION_ITEMS.length);
        assert.deepStrictEqual(
            items.map(item => item.command?.command),
            CUSTOMIZATION_ITEMS.map(item => item.run),
        );
        assert.ok(items.every(item => item.iconPath.id !== 'lock'));
    }
});

test('detailed tutorial places landing page after push throughout', () => {
    const getTutorialHtml = eval(`(${_extractFn('getTutorialHtml')})`);
    const html = getTutorialHtml();
    const nav = html.match(/<nav>([\s\S]*?)<\/nav>/)[1];
    assert.deepStrictEqual(
        [...nav.matchAll(/href="#([^"]+)"/g)].slice(-2).map(match => match[1]),
        ['push', 'landing-page'],
    );
    const workflow = html.match(/<ol>([\s\S]*?)<\/ol>/)[1];
    assert.deepStrictEqual(
        [...workflow.matchAll(/<strong>([^<]+)<\/strong>/g)].slice(-2).map(match => match[1]),
        ['Push', 'Customize landing page'],
    );
    assert.deepStrictEqual(
        [...html.matchAll(/<section id="([^"]+)">/g)].slice(-2).map(match => match[1]),
        ['push', 'landing-page'],
    );
    assert.match(html, /<code>\/landing-page<\/code>/);
});

console.log('\nactionState logic:');

test('action with no requires is always enabled', () => {
    const result = actionState(ACTIONS[0], new Set());
    assert.strictEqual(result.enabled, true);
    assert.strictEqual(result.blockedBy, null);
});

test('action is disabled when requires are unmet', () => {
    const create = ACTIONS.find(a => a.id === 'create');
    const result = actionState(create, new Set());
    assert.strictEqual(result.enabled, false);
    assert.ok(Array.isArray(result.blockedBy));
    assert.ok(result.blockedBy.length > 0);
});

test('action is enabled when all requires are met', () => {
    const create = ACTIONS.find(a => a.id === 'create');
    const result = actionState(create, new Set(['setup']));
    assert.strictEqual(result.enabled, true);
    assert.strictEqual(result.blockedBy, null);
});

test('evaluate requires setup', () => {
    const evaluate = ACTIONS.find(a => a.id === 'evaluate');
    // Not enabled before setup.
    let result = actionState(evaluate, new Set());
    assert.strictEqual(result.enabled, false);
    // Enabled once setup is done.
    result = actionState(evaluate, new Set(['setup']));
    assert.strictEqual(result.enabled, true);
});

test('done reflects whether action itself is completed', () => {
    const setup = ACTIONS[0];
    assert.strictEqual(actionState(setup, new Set()).done, false);
    assert.strictEqual(actionState(setup, new Set(['setup'])).done, true);
});

test('blockedBy contains human-readable labels', () => {
    const push = ACTIONS.find(a => a.id === 'push');
    const result = actionState(push, new Set());
    assert.ok(result.blockedBy.includes('Setup'));
});

console.log('\nCHAT_ONLY_LAYOUT settings:');

test('hides activity bar', () => {
    assert.strictEqual(CHAT_ONLY_LAYOUT['workbench.activityBar.location'], 'hidden');
});

test('hides menu bar', () => {
    assert.strictEqual(CHAT_ONLY_LAYOUT['window.menuBarVisibility'], 'hidden');
});

test('hides status bar', () => {
    assert.strictEqual(CHAT_ONLY_LAYOUT['workbench.statusBar.visible'], false);
});

test('hides editor tabs', () => {
    assert.strictEqual(CHAT_ONLY_LAYOUT['workbench.editor.showTabs'], 'none');
});

test('disables startup editor', () => {
    assert.strictEqual(CHAT_ONLY_LAYOUT['workbench.startupEditor'], 'none');
});

console.log('\npackage.json:');

const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, 'package.json'), 'utf8'));

test('view container is in activitybar (primary sidebar)', () => {
    assert.ok(pkg.contributes.viewsContainers.activitybar);
    assert.strictEqual(pkg.contributes.viewsContainers.activitybar[0].id, 'essMakerActions');
});

test('topic command titles expose the supported authoring actions', () => {
    const commands = new Map(pkg.contributes.commands.map(command => [
        command.command, command.title,
    ]));
    assert.strictEqual(
        commands.get('essMaker.runCreate'),
        'ESS Maker: Create a topic',
    );
    assert.strictEqual(
        commands.get('essMaker.runUpdate'),
        'Agent Developer Kit: Modify a topic',
    );
});

test('quick start view is a tree (no webview type)', () => {
    const view = pkg.contributes.views.essMakerActions[0];
    assert.strictEqual(view.type, undefined);
    assert.strictEqual(view.id, 'essMaker.actionsView');
});

test('customization view is a tree named Customization (no guidance webview)', () => {
    const views = pkg.contributes.views.essMakerActions;
    const opts = views.find((v) => v.id === 'essMaker.customizationView');
    assert.ok(opts, 'customizationView missing');
    assert.strictEqual(opts.type, undefined);
    assert.strictEqual(opts.name, 'Customization');
    assert.ok(!views.some((v) => v.id === 'essMaker.customizationInfoView'),
        'customizationInfoView should be removed');
});

test('activates during startup so the guided layout is ready before startup settles', () => {
    assert.ok(pkg.activationEvents.includes('*'));
    assert.ok(!pkg.activationEvents.includes('onStartupFinished'));
});

test('package version matches the current Maker artifact release', () => {
    assert.strictEqual(pkg.version, '0.4.46');
    assert.ok(fs.existsSync(path.join(__dirname, `ess-maker-profile-${pkg.version}.vsix`)));
    assert.ok(!fs.existsSync(path.join(__dirname, 'ess-maker-profile-0.4.44.vsix')));
});

test('updates layout settings concurrently during startup', () => {
    assert.ok(
        /Promise\.all\(Object\.entries\(settings\)\.map/.test(src),
        'layout settings should be updated concurrently'
    );
});

test('awaits the first Maker layout before completing activation dispatch', () => {
    assert.ok(
        /await applyGuidedLayout\(\{ silent: true, firstRun: true \}\)/.test(src),
        'first Maker layout should be awaited'
    );
    assert.ok(
        /firstRun \? 350 : 200/.test(src),
        'first-run layout should not retain the old multi-second delay'
    );
});

test('does not persist first-run state when an essential layout command fails', () => {
    assert.ok(/async function requireRun\(commandId, \.\.\.args\)/.test(src));
    assert.ok(/await requireRun\('workbench\.view\.extension\.essMakerActions'\)/.test(src));
    assert.ok(/await openGettingStarted\(undefined, \{ required: true \}\)/.test(src));
    assert.ok(/await requireRun\('workbench\.action\.chat\.open'\)/.test(src));
    assert.ok(
        /await applyGuidedLayout\(\{ silent: true, firstRun: true \}\);\s*await context\.globalState\.update\(APPLIED_KEY, true\)/.test(src),
        'first-run state must follow the awaited guided layout'
    );
});

test('exposes the essMaker.autoUpdateCheck opt-out setting', () => {
    const prop = pkg.contributes.configuration.properties['essMaker.autoUpdateCheck'];
    assert.ok(prop, 'essMaker.autoUpdateCheck missing from configuration');
    assert.strictEqual(prop.type, 'boolean');
    assert.strictEqual(prop.default, true);
});

console.log('\nfirst-install mode dispatch (ADO #7895603):');

test('extension does not prompt for mode inside VS Code', () => {
    // The mode is resolved in the installer CLI before VS Code launches
    // (setup/Install-EssAdk.ps1 + install-ess-adk.sh prompt there), so
    // essMaker.mode is already written to settings.json by the time the
    // extension activates. If the extension prompted here on first
    // launch, its picker would race the theme picker + Copilot sign-in
    // that VS Code renders on first launch, so we guard against a mode
    // picker regressing into the extension.
    assert.ok(!/async function promptForInstallMode/.test(src), 'promptForInstallMode should not exist; the installer prompts in the CLI');
    assert.ok(!/showQuickPick\([\s\S]{0,200}?Maker \(recommended\)/.test(src), 'in-VS-Code Maker/Developer picker should not exist');
});

test('firstInstallDispatch defaults blank / "prompt" installer values to maker', () => {
    assert.ok(/if\s*\(!effectiveMode \|\| effectiveMode === 'prompt'\)/.test(src), 'fallback branch should still guard blank / prompt');
    assert.ok(/effectiveMode = 'maker'/.test(src), 'fallback should default to maker without a modal');
});

test('firstInstallDispatch persists the resolved mode to global settings', () => {
    assert.ok(/'essMaker\.mode',[\s\S]*?ConfigurationTarget\.Global/.test(src), 'resolved mode should be persisted with ConfigurationTarget.Global');
});

test('developer mode does NOT inject /setup from the extension (installer owns dispatch)', () => {
    // F-3 regression guard: the installer already runs ``code chat "/setup"``
    // for developer mode before launching VS Code, so injecting again in
    // the extension opens two /setup chats on the fresh-install path.
    // The isDeveloperMode branch of firstInstallDispatch must therefore
    // not call injectSetup / waitForWelcomeWizard.
    const devBranch = src.match(/if\s*\(isDeveloperMode\)\s*\{([\s\S]*?)\n\s*return;\s*\n\s*\}/);
    assert.ok(devBranch, 'isDeveloperMode branch not found in firstInstallDispatch');
    assert.ok(!/injectSetup\s*\(/.test(devBranch[1]), 'developer branch must not call injectSetup - installer owns /setup dispatch');
    assert.ok(!/waitForWelcomeWizard\s*\(/.test(devBranch[1]), 'developer branch must not wait for welcome wizard to inject /setup');
});

test('legacy essMaker.mode values are normalized (lite -> maker, standard -> developer)', () => {
    assert.ok(/function normalizeInstallerMode/.test(src), 'normalizeInstallerMode helper missing');
    assert.ok(/if\s*\(mode === 'lite'\)\s*return 'maker'/.test(src), "'lite' should be normalized to 'maker'");
    assert.ok(/if\s*\(mode === 'standard'\)\s*return 'developer'/.test(src), "'standard' should be normalized to 'developer'");
    assert.ok(/normalizeInstallerMode\(installerMode\)/.test(src), 'firstInstallDispatch should normalize before checking fallback');
});

test('essMaker.mode config schema accepts the new maker/developer values', () => {
    const modeProp = pkg.contributes.configuration.properties['essMaker.mode'];
    assert.ok(modeProp, 'essMaker.mode missing from configuration');
    assert.ok(modeProp.enum.includes('maker'), "enum should include 'maker'");
    assert.ok(modeProp.enum.includes('developer'), "enum should include 'developer'");
    assert.ok(modeProp.enum.includes('lite'), "enum should still include legacy 'lite'");
    assert.ok(modeProp.enum.includes('standard'), "enum should still include legacy 'standard'");
});

console.log('\nauto-update: parseLsRemoteSha:');

test('extracts sha from a ls-remote line', () => {
    const out = 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678\trefs/heads/main\n';
    assert.strictEqual(parseLsRemoteSha(out), 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678');
});

test('lowercases and picks the first non-empty line', () => {
    const out = '\n\nABCDEF1234567890ABCDEF1234567890ABCDEF12\trefs/heads/main';
    assert.strictEqual(parseLsRemoteSha(out), 'abcdef1234567890abcdef1234567890abcdef12');
});

test('returns null for empty or non-sha output', () => {
    assert.strictEqual(parseLsRemoteSha(''), null);
    assert.strictEqual(parseLsRemoteSha(null), null);
    assert.strictEqual(parseLsRemoteSha('fatal: could not read from remote'), null);
});

console.log('\nauto-update: localIsBehind:');

test('true when shas differ', () => {
    assert.strictEqual(localIsBehind('aaaaaaa', 'bbbbbbb'), true);
});

test('false when shas match (case/space-insensitive)', () => {
    assert.strictEqual(localIsBehind('ABCDEF0', ' abcdef0 '), false);
});

test('false when either sha is missing', () => {
    assert.strictEqual(localIsBehind('', 'abcdef0'), false);
    assert.strictEqual(localIsBehind('abcdef0', null), false);
});

console.log('\nauto-update: compareVersions / extensionIsStale:');

test('compareVersions orders correctly', () => {
    assert.strictEqual(compareVersions('0.4.24', '0.4.23'), 1);
    assert.strictEqual(compareVersions('0.4.23', '0.4.24'), -1);
    assert.strictEqual(compareVersions('0.4.24', '0.4.24'), 0);
    assert.strictEqual(compareVersions('1.0', '0.9.9'), 1);
});

test('extensionIsStale true only when repo version is newer', () => {
    assert.strictEqual(extensionIsStale('0.4.23', '0.4.24'), true);
    assert.strictEqual(extensionIsStale('0.4.24', '0.4.24'), false);
    assert.strictEqual(extensionIsStale('0.4.25', '0.4.24'), false);
});

test('landing-page package prompts existing 0.4.33 installs to reinstall', () => {
    const packageJson = JSON.parse(fs.readFileSync(path.join(__dirname, 'package.json'), 'utf8'));
    assert.strictEqual(extensionIsStale('0.4.33', packageJson.version), true);
    assert.ok(ACTIONS.some((action) => action.id === 'landingPage'));
});

test('announcement package prompts existing 0.4.25 installs to reinstall', () => {
    assert.strictEqual(compareVersions(pkg.version, '0.4.25'), 1);
    assert.strictEqual(extensionIsStale('0.4.25', pkg.version), true);
    assert.ok(ACTIONS.some((action) => action.id === 'announcements'));
});

test('extensionIsStale false when a version is missing', () => {
    assert.strictEqual(extensionIsStale(undefined, '0.4.24'), false);
    assert.strictEqual(extensionIsStale('0.4.24', null), false);
});

console.log('\nauto-update: classifyPullError:');

test('classifies offline errors', () => {
    assert.strictEqual(classifyPullError('fatal: unable to access ... Could not resolve host: github.com').kind, 'offline');
});

test('classifies non-fast-forward / diverged errors', () => {
    assert.strictEqual(classifyPullError('fatal: Not possible to fast-forward, aborting.').kind, 'diverged');
});

test('classifies dirty working tree errors', () => {
    assert.strictEqual(classifyPullError('error: Your local changes to the following files would be overwritten by merge').kind, 'dirty');
});

test('reports repository corruption without destructive recovery advice', () => {
    const result = classifyPullError('fatal: pack has unresolved deltas');
    assert.strictEqual(result.kind, 'corrupt');
    assert.match(result.guidance, /preserve/i);
    assert.doesNotMatch(classifyPullError('not possible to fast-forward').guidance, /reset --hard/i);
});

test('falls back to unknown with actionable guidance', () => {
    const r = classifyPullError('some other git failure');
    assert.strictEqual(r.kind, 'unknown');
    assert.ok(/re-run the ESS installer/i.test(r.guidance));
});

console.log('\nauto-update: parseCommitCount:');

test('parses a plain integer count', () => {
    assert.strictEqual(parseCommitCount('3\n'), 3);
    assert.strictEqual(parseCommitCount('  42 '), 42);
    assert.strictEqual(parseCommitCount('0'), 0);
});

test('returns null for empty / non-numeric output', () => {
    assert.strictEqual(parseCommitCount(''), null);
    assert.strictEqual(parseCommitCount(null), null);
    assert.strictEqual(parseCommitCount(undefined), null);
    assert.strictEqual(parseCommitCount('fatal: bad revision'), null);
    assert.strictEqual(parseCommitCount('3 extra'), null);
});

console.log('\nauto-update: formatUpdateMessage:');

test('uses singular for one commit behind', () => {
    assert.strictEqual(
        formatUpdateMessage(1),
        'Your ESS ADK is 1 commit behind. Please update now to get the latest.',
    );
});

test('uses plural for multiple commits behind', () => {
    assert.strictEqual(
        formatUpdateMessage(5),
        'Your ESS ADK is 5 commits behind. Please update now to get the latest.',
    );
});

test('falls back to generic message when count is unknown / zero', () => {
    const generic = 'A newer version of the ESS ADK is available.';
    assert.strictEqual(formatUpdateMessage(null), generic);
    assert.strictEqual(formatUpdateMessage(undefined), generic);
    assert.strictEqual(formatUpdateMessage(0), generic);
    assert.strictEqual(formatUpdateMessage(NaN), generic);
});

// --- Summary ---
console.log(`\n${passed + failed} tests, ${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);
