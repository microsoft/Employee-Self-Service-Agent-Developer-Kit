// Offline regression tests exercise the production updater against real Git repositories.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const source = fs.readFileSync(path.join(__dirname, 'extension.js'), 'utf8');
const releaseBranch = source.match(/const UPDATE_BRANCH = '([^']+)'/)[1];
const functions = ['releaseFetchArgs', 'applyReleaseUpdate'].map((name) =>
    source.match(new RegExp(`(?:async )?function ${name}\\([\\s\\S]*?\\n\\}`))[0]
).join('\n');

function git(cwd, ...args) {
    const result = spawnSync('git', args, {
        cwd, encoding: 'utf8',
        env: {
            ...process.env, GIT_TERMINAL_PROMPT: '0',
            GIT_AUTHOR_NAME: 'Test', GIT_AUTHOR_EMAIL: 'test@example.invalid',
            GIT_COMMITTER_NAME: 'Test', GIT_COMMITTER_EMAIL: 'test@example.invalid',
        },
    });
    return { ok: result.status === 0, code: result.status, stdout: result.stdout || '', stderr: result.stderr || '' };
}

function mustGit(cwd, ...args) {
    const result = git(cwd, ...args);
    assert.ok(result.ok, `${args.join(' ')}: ${result.stderr}`);
    return result.stdout.trim();
}

function fixture(t) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'adk-update-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    const remote = path.join(root, 'remote');
    const local = path.join(root, 'local');
    fs.mkdirSync(remote);
    mustGit(remote, 'init', '-b', releaseBranch);
    fs.writeFileSync(path.join(remote, 'tracked.txt'), 'initial\n');
    mustGit(remote, 'add', '.');
    mustGit(remote, 'commit', '-m', 'initial');
    mustGit(root, 'clone', remote, local);
    const initial = mustGit(local, 'rev-parse', 'HEAD');
    fs.writeFileSync(path.join(remote, 'tracked.txt'), 'release update\n');
    mustGit(remote, 'commit', '-am', 'release update');
    const latest = mustGit(remote, 'rev-parse', 'HEAD');
    mustGit(remote, 'branch', 'unrelated/feature');
    mustGit(remote, 'tag', 'unrelated-tag');
    const calls = [];
    const runGit = async (args, cwd) => {
        calls.push(args);
        return git(cwd, ...args);
    };
    const createUpdater = (runner = runGit) => vm.runInNewContext(
        `const UPDATE_BRANCH = '${releaseBranch}';\n${functions}\napplyReleaseUpdate`,
        { runGit: runner },
    );
    return { remote, local, initial, latest, calls, runGit, createUpdater };
}

test('existing all-branch clones fetch only the release branch and fast-forward', async (t) => {
    const f = fixture(t);
    assert.match(mustGit(f.local, 'config', '--get', 'remote.origin.fetch'), /\*/);
    assert.ok((await f.createUpdater()(f.local)).ok);
    assert.equal(mustGit(f.local, 'rev-parse', 'HEAD'), f.latest);
    assert.equal(git(f.local, 'show-ref', '--verify', 'refs/remotes/origin/unrelated/feature').ok, false);
    assert.equal(git(f.local, 'show-ref', '--verify', 'refs/tags/unrelated-tag').ok, false);
    assert.match(mustGit(f.local, 'config', '--get', 'remote.origin.fetch'), /\*/);
});

test('feature branches and detached HEADs are left untouched', async (t) => {
    const f = fixture(t);
    for (const args of [['checkout', '-b', 'my-feature'], ['checkout', '--detach']]) {
        mustGit(f.local, ...args);
        assert.equal((await f.createUpdater()(f.local)).ok, false);
        assert.equal(mustGit(f.local, 'rev-parse', 'HEAD'), f.initial);
    }
    assert.equal(f.calls.some((args) => args[0] === 'fetch'), false);
});

test('dirty tracked files and diverged commits are preserved', async (t) => {
    const f = fixture(t);
    const file = path.join(f.local, 'tracked.txt');
    fs.writeFileSync(file, 'local work\n');
    assert.equal((await f.createUpdater()(f.local)).ok, false);
    assert.equal(fs.readFileSync(file, 'utf8'), 'local work\n');
    mustGit(f.local, 'commit', '-am', 'local work');
    const localCommit = mustGit(f.local, 'rev-parse', 'HEAD');
    assert.equal((await f.createUpdater()(f.local)).ok, false);
    assert.equal(mustGit(f.local, 'rev-parse', 'HEAD'), localCommit);
    assert.equal(fs.readFileSync(file, 'utf8'), 'local work\n');
});

test('switching branches during fetch never merges into the new branch', async (t) => {
    const f = fixture(t);
    const update = f.createUpdater(async (args, cwd) => {
        const result = await f.runGit(args, cwd);
        if (args[0] === 'fetch') mustGit(cwd, 'checkout', '-b', 'changed-during-fetch');
        return result;
    });
    assert.equal((await update(f.local)).ok, false);
    assert.equal(mustGit(f.local, 'branch', '--show-current'), 'changed-during-fetch');
    assert.equal(mustGit(f.local, 'rev-parse', 'HEAD'), f.initial);
    assert.equal(f.calls.some((args) => args[0] === 'merge'), false);
});

test('fetch errors are returned without attempting a merge', async (t) => {
    const f = fixture(t);
    const update = f.createUpdater(async (args, cwd) => args[0] === 'fetch'
        ? { ok: false, code: 128, stdout: '', stderr: 'fatal: unresolved deltas' }
        : f.runGit(args, cwd));
    const result = await update(f.local);
    assert.match(result.stderr, /unresolved deltas/);
    assert.equal(f.calls.some((args) => args[0] === 'merge'), false);
    assert.equal(mustGit(f.local, 'rev-parse', 'HEAD'), f.initial);
});
