import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { afterEach, beforeEach, describe, it } from 'node:test';
import {
    APP_API,
    APP_WEB_1,
    APP_WORKER,
    DEP_OLD,
    DEP_PREVIOUS,
    INFRA_1,
    startFakeApi,
    TOKEN,
    type FakeApi,
} from 'fake-api';
import { run, tempConfigHome, type RunResult } from './helpers';

let api: FakeApi;
let home: { dir: string; cleanup: () => Promise<void> };
let env: Record<string, string>;

beforeEach(async () => {
    api = await startFakeApi();
    home = await tempConfigHome();
    env = { XDG_CONFIG_HOME: home.dir, LAUNCHPAD_API_URL: api.url };
});

afterEach(async () => {
    await api.close();
    await home.cleanup();
});

const configFile = () => path.join(home.dir, 'launchpad', 'config.json');
const authed = () => ({ ...env, LAUNCHPAD_TOKEN: TOKEN });
const json = (r: RunResult) => JSON.parse(r.stdout);

describe('login and config', () => {
    it('validates the token, stores it 0600 in a 0700 dir, and never prints it', async () => {
        const r = await run(['login', '--token', TOKEN], { env });
        assert.equal(r.code, 0);
        assert.match(r.stdout, /Logged in as dev@example.test/);
        assert.equal((await stat(configFile())).mode & 0o777, 0o600);
        assert.equal((await stat(path.dirname(configFile()))).mode & 0o777, 0o700);
        assert.equal(JSON.parse(await readFile(configFile(), 'utf8')).token, TOKEN);
        const me = await run(['whoami'], { env });
        assert.equal(me.code, 0);
        assert.match(me.stdout, /scope deploy/);
    });

    it('reads the token from piped stdin when not a terminal', async () => {
        const r = await run(['login'], { env, stdin: `${TOKEN}\n` });
        assert.equal(r.code, 0);
        assert.equal(JSON.parse(await readFile(configFile(), 'utf8')).token, TOKEN);
    });

    it('reads the token from LAUNCHPAD_TOKEN', async () => {
        const r = await run(['login'], { env: authed() });
        assert.equal(r.code, 0);
    });

    it('rejects a malformed token with exit 2 and stores nothing', async () => {
        const r = await run(['login', '--token', 'not-a-token'], { env });
        assert.equal(r.code, 2);
        await assert.rejects(stat(configFile()));
    });

    it('rejects a token the server refuses with exit 3 and stores nothing', async () => {
        api.state.tokenProblem = 'token_revoked';
        const r = await run(['login', '--token', TOKEN], { env });
        assert.equal(r.code, 3);
        assert.match(r.stderr, /revoked/);
        await assert.rejects(stat(configFile()));
    });

    it('logout removes the stored token', async () => {
        await run(['login', '--token', TOKEN], { env });
        const r = await run(['logout'], { env });
        assert.equal(r.code, 0);
        await assert.rejects(stat(configFile()));
        const again = await run(['whoami'], { env });
        assert.equal(again.code, 3);
        assert.match(again.stderr, /launchpad login/);
    });
});

describe('read commands', () => {
    it('whoami and orgs, human and --json', async () => {
        const w = await run(['whoami', '--json'], { env: authed() });
        assert.equal(json(w).user.email, 'dev@example.test');
        const o = await run(['orgs', '--json'], { env: authed() });
        assert.deepEqual(json(o).organizations[0].name, 'Acme');
        const h = await run(['orgs'], { env: authed() });
        assert.match(h.stdout, /Acme/);
    });

    it('lists infrastructures', async () => {
        const r = await run(['infra', 'list'], { env: authed() });
        assert.match(r.stdout, /prod\s+aws\s+ecs_fargate/);
        const j = await run(['infra', 'list', '--json'], { env: authed() });
        assert.equal(json(j).length, 2);
    });

    it('lists applications across all infrastructures or one', async () => {
        const all = json(await run(['apps', 'list', '--json'], { env: authed() }));
        assert.equal(all.length, 4);
        assert.equal(all[0].infrastructure_name, 'prod');
        const one = json(
            await run(['apps', 'list', '--infra', INFRA_1, '--json'], { env: authed() }),
        );
        assert.equal(one.length, 2);
        const missing = await run(['apps', 'list', '--infra', 'nope'], { env: authed() });
        assert.equal(missing.code, 5);
    });

    it('shows status by name and by id and never prints env values', async () => {
        const byName = await run(['apps', 'status', 'api'], { env: authed() });
        assert.equal(byName.code, 0);
        assert.match(byName.stdout, /status:\s+FAILED/);
        assert.match(byName.stdout, /build failed/);
        assert.match(byName.stdout, /install: npm ci\n/);
        assert.match(byName.stdout, /build:\s+npm run build\n/);
        assert.match(byName.stdout, /start:\s+node server\.js\n/);
        assert.match(
            byName.stdout,
            /how to fix:\n {2}1\. Check the Dockerfile path in Settings\.\n {2}2\. Click Retry\./,
        );
        const byId = await run(['apps', 'status', APP_WEB_1, '--json'], { env: authed() });
        assert.equal(json(byId).name, 'web');
        assert.ok(!byId.stdout.includes('install:'));
        for (const r of [byName, byId]) {
            assert.ok(!r.stdout.includes('masked-value-should-never-print'));
            assert.ok(!r.stdout.includes('DATABASE_URL'));
        }
    });

    it('lists the fixes read only: titles and files, no repository text, and no way to open one', async () => {
        const r = await run(['apps', 'fixes', 'api'], { env: authed() });
        assert.equal(r.code, 0);
        assert.match(r.stdout, /node-start-script: Add a start script to package\.json/);
        assert.match(r.stdout, /modified package\.json \(100644\)/);
        assert.match(r.stdout, /needs a signed-in session, not an API token/);
        assert.ok(!r.stdout.includes('SECRET-LINE-FROM-REPO'));
        const asJson = await run(['apps', 'fixes', 'api', '--json'], { env: authed() });
        assert.ok(!asJson.stdout.includes('SECRET-LINE-FROM-REPO'));
    });

    it('errors on an ambiguous name with candidates, and 404 on an unknown one', async () => {
        const amb = await run(['apps', 'status', 'web'], { env: authed() });
        assert.equal(amb.code, 2);
        assert.match(amb.stderr, /matches 2 applications/);
        assert.match(amb.stderr, new RegExp(APP_WEB_1));
        const none = await run(['apps', 'status', 'ghost'], { env: authed() });
        assert.equal(none.code, 5);
    });

    it('strips terminal control characters from log lines', async () => {
        api.state.logs = [{ timestamp: 't', message: 'hello \u001b[31mred\u001b[0m\u0007' }];
        const r = await run(['apps', 'logs', 'api'], { env: authed() });
        assert.ok(!r.stdout.includes('\u001b'));
        assert.match(r.stdout, /hello \[31mred\[0m/);
    });
});

describe('logs', () => {
    it('prints the last N lines', async () => {
        api.state.logs = Array.from({ length: 10 }, (_, i) => ({
            timestamp: `t${i}`,
            message: `m${i}`,
        }));
        const r = await run(['apps', 'logs', 'api', '--lines', '3'], { env: authed() });
        assert.equal(r.stdout.trim().split('\n').length, 3);
        assert.match(r.stdout, /m9/);
        assert.ok(!r.stdout.includes('m6'));
        const bad = await run(['apps', 'logs', 'api', '--lines', '0'], { env: authed() });
        assert.equal(bad.code, 2);
    });

    it('--follow polls with the cursor, prints only new lines and terminates', async () => {
        const e = {
            ...authed(),
            LAUNCHPAD_FOLLOW_INTERVAL_MS: '20',
            LAUNCHPAD_FOLLOW_MAX_POLLS: '5',
        };
        setTimeout(() => api.state.logs.push({ timestamp: 't9', message: 'late line' }), 30);
        const r = await run(['apps', 'logs', 'api', '--follow', '--json'], { env: e });
        assert.equal(r.code, 0);
        const events = r.stdout
            .trim()
            .split('\n')
            .map((l) => JSON.parse(l));
        assert.deepEqual(
            events.map((x) => x.message),
            ['server started', 'listening on 8080', 'late line'],
        );
        const logCalls = api.requests.filter((q) => q.path.endsWith('/logs'));
        assert.equal(logCalls.length, 6);
        assert.equal(logCalls[0]?.query.cursor, undefined);
        assert.equal(logCalls[1]?.query.cursor, '2');
    });

    it('--follow stops on abort', async () => {
        const controller = new AbortController();
        setTimeout(() => controller.abort(), 50);
        const e = { ...authed(), LAUNCHPAD_FOLLOW_INTERVAL_MS: '10000' };
        const r = await run(['apps', 'logs', 'api', '-f'], { env: e, signal: controller.signal });
        assert.equal(r.code, 0);
    });
});

describe('mutating commands', () => {
    it('deploy, sleep and wake POST to the app', async () => {
        for (const verb of ['deploy', 'sleep', 'wake']) {
            const r = await run(['apps', verb, 'worker', '--json'], { env: authed() });
            assert.equal(r.code, 0, r.stderr);
            assert.equal(json(r).action, verb);
        }
        assert.deepEqual(
            api.mutations().map((m) => m.path),
            ['deploy', 'sleep', 'wake'].map((v) => `/api/applications/${APP_WORKER}/${v}`),
        );
    });

    it('redeploy retries a FAILED app and deploys otherwise', async () => {
        const failed = await run(['apps', 'redeploy', 'api'], { env: authed() });
        assert.match(failed.stdout, /retrying the failed deployment/);
        const ok = await run(['apps', 'redeploy', 'worker', '--json'], { env: authed() });
        assert.equal(json(ok).mode, 'deploy');
        assert.deepEqual(
            api.mutations().map((m) => m.path),
            [`/api/applications/${APP_API}/retry`, `/api/applications/${APP_WORKER}/deploy`],
        );
    });

    it('rollback without --yes on a non-terminal explains and does nothing', async () => {
        const r = await run(['apps', 'rollback', 'api'], { env: authed() });
        assert.equal(r.code, 2);
        assert.match(r.stdout, new RegExp(DEP_PREVIOUS));
        assert.match(r.stderr, /--yes/);
        assert.equal(api.mutations().length, 0);
    });

    it('rollback --yes targets the previous successful deployment', async () => {
        const r = await run(['apps', 'rollback', 'api', '--yes', '--json'], { env: authed() });
        assert.equal(r.code, 0, r.stderr);
        assert.equal(json(r).deployment_id, DEP_PREVIOUS);
        assert.equal(
            api.mutations()[0]?.path,
            `/api/applications/${APP_API}/deployments/${DEP_PREVIOUS}/rollback`,
        );
    });

    it('rollback --to picks a specific deployment and 404s on an unknown one', async () => {
        const r = await run(['apps', 'rollback', 'api', '--to', DEP_OLD, '-y'], { env: authed() });
        assert.equal(r.code, 0, r.stderr);
        assert.match(api.mutations()[0]?.path ?? '', new RegExp(DEP_OLD));
        const bad = await run(['apps', 'rollback', 'api', '--to', INFRA_1, '-y'], {
            env: authed(),
        });
        assert.equal(bad.code, 5);
    });

    it('rollback confirms on a terminal', async () => {
        const r = await run(['apps', 'rollback', 'api'], {
            env: authed(),
            interactive: true,
            stdin: 'n\n',
        });
        assert.equal(r.code, 2);
        assert.equal(api.mutations().length, 0);
    });
});

describe('errors and exit codes', () => {
    it('expired token -> 3 with guidance', async () => {
        api.state.tokenProblem = 'token_expired';
        const r = await run(['whoami'], { env: authed() });
        assert.equal(r.code, 3);
        assert.match(r.stderr, /Settings > API tokens/);
    });

    it('read-only token on a mutation -> 4 naming the deploy scope', async () => {
        api.state.scope = 'read';
        const r = await run(['apps', 'deploy', 'worker'], { env: authed() });
        assert.equal(r.code, 4);
        assert.match(r.stderr, /needs the `deploy` scope/);
    });

    it('rate limit -> 6 with Retry-After', async () => {
        api.state.force = () => ({
            status: 429,
            body: { message: 'slow', code: 'rate_limited' },
            headers: { 'retry-after': '17' },
        });
        const r = await run(['infra', 'list'], { env: authed() });
        assert.equal(r.code, 6);
        assert.match(r.stderr, /Retry after 17s/);
    });

    it('503 -> 7', async () => {
        api.state.force = () => ({ status: 503, body: { message: 'auth down' } });
        assert.equal((await run(['whoami'], { env: authed() })).code, 7);
    });

    it('unreachable host -> 7', async () => {
        const dead = await startFakeApi();
        const url = dead.url;
        await dead.close();
        const r = await run(['whoami'], { env: { ...authed(), LAUNCHPAD_API_URL: url } });
        assert.equal(r.code, 7);
    });

    it('retries an idempotent GET after a dropped connection', async () => {
        api.state.failConnectionsLeft = 1;
        const r = await run(['whoami'], { env: authed() });
        assert.equal(r.code, 0, r.stderr);
    });

    it('does not retry a POST after a dropped connection', async () => {
        api.state.failPostConnections = true;
        const r = await run(['apps', 'deploy', APP_WORKER], { env: authed() });
        assert.equal(r.code, 7);
        assert.equal(api.mutations().length, 0);
    });

    it('--json errors are JSON on stderr with nothing on stdout', async () => {
        api.state.tokenProblem = 'token_invalid';
        const r = await run(['whoami', '--json'], { env: authed() });
        assert.equal(r.stdout, '');
        const body = JSON.parse(r.stderr);
        assert.equal(body.error.code, 'token_invalid');
        assert.equal(body.error.exit_code, 3);
    });

    it('usage errors -> 2', async () => {
        assert.equal((await run(['bogus'], { env: authed() })).code, 2);
        assert.equal((await run(['apps', 'status'], { env: authed() })).code, 2);
        assert.equal((await run(['whoami', '--nope'], { env: authed() })).code, 2);
    });

    it('refuses plain http to a non-local host without sending the token', async () => {
        const r = await run(['whoami', '--api-url', 'http://api.example.com'], { env: authed() });
        assert.equal(r.code, 2);
        assert.equal(api.requests.length, 0);
        assert.match(r.stderr, /plain http/);
    });

    it('--help and --version exit 0', async () => {
        const h = await run(['--help']);
        assert.equal(h.code, 0);
        assert.match(h.stdout, /apps rollback/);
        const v = await run(['--version']);
        assert.match(v.stdout, /^\d+\.\d+\.\d+/);
    });
});
