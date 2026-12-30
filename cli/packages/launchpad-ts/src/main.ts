import { parseArgs } from 'node:util';
import { EXIT, exitCodeFor, friendlyMessage, redact, UsageError } from 'launchpad-api-client';
import {
    appsDeploy,
    appsFixes,
    appsList,
    appsLogs,
    appsRedeploy,
    appsRollback,
    appsSleep,
    appsStatus,
    appsWake,
    infraList,
} from './commands-apps';
import { login, logout, orgs, whoami } from './commands-auth';
import { VERSION, type Ctx, type Options } from './context';
import { HELP } from './help';
import type { Io } from './io';
import { makeOut } from './output';

const OPTION_SPEC = {
    json: { type: 'boolean' },
    'api-url': { type: 'string' },
    'insecure-http': { type: 'boolean' },
    help: { type: 'boolean', short: 'h' },
    version: { type: 'boolean', short: 'v' },
    token: { type: 'string' },
    infra: { type: 'string' },
    follow: { type: 'boolean', short: 'f' },
    lines: { type: 'string', short: 'n' },
    minutes: { type: 'string' },
    container: { type: 'string' },
    previous: { type: 'boolean' },
    to: { type: 'string' },
    yes: { type: 'boolean', short: 'y' },
} as const;

const MUTATING = new Set(['deploy', 'redeploy', 'rollback', 'sleep', 'wake']);

type Handler = (ctx: Ctx, arg: string) => Promise<void>;

const APP_COMMANDS: Record<string, Handler> = {
    status: appsStatus,
    logs: appsLogs,
    fixes: appsFixes,
    deploy: appsDeploy,
    redeploy: appsRedeploy,
    rollback: appsRollback,
    sleep: appsSleep,
    wake: appsWake,
};

function toOptions(values: Record<string, string | boolean | undefined>): Options {
    return {
        json: values.json === true,
        apiUrl: values['api-url'] as string | undefined,
        insecureHttp: values['insecure-http'] === true,
        token: values.token as string | undefined,
        infra: values.infra as string | undefined,
        follow: values.follow === true,
        lines: values.lines as string | undefined,
        minutes: values.minutes as string | undefined,
        container: values.container as string | undefined,
        previous: values.previous === true,
        to: values.to as string | undefined,
        yes: values.yes === true,
    };
}

async function dispatch(ctx: Ctx, words: string[]): Promise<void> {
    const [group, sub, arg] = words;
    if (group === 'login') return login(ctx);
    if (group === 'logout') return logout(ctx);
    if (group === 'whoami') return whoami(ctx);
    if (group === 'orgs') return orgs(ctx);
    if (group === 'infra' && sub === 'list') return infraList(ctx);
    if (group === 'apps' && sub === 'list') return appsList(ctx);
    const handler = group === 'apps' && sub ? APP_COMMANDS[sub] : undefined;
    if (handler) {
        if (!arg) throw new UsageError(`Usage: launchpad apps ${sub} <app>`);
        return handler(ctx, arg);
    }
    throw new UsageError(`Unknown command: ${words.join(' ')}. Run \`launchpad --help\`.`);
}

function reportError(io: Io, json: boolean, err: unknown, words: string[]): number {
    const needsDeploy = words[0] === 'apps' && MUTATING.has(words[1] ?? '');
    const code = exitCodeFor(err);
    const message = redact(friendlyMessage(err, { needsDeploy }), io.env.LAUNCHPAD_TOKEN);
    if (json) {
        const detail = err as { status?: number; code?: string; retryAfter?: number };
        const body = {
            error: {
                message,
                code: detail.code,
                status: detail.status,
                retry_after: detail.retryAfter,
                exit_code: code,
            },
        };
        io.stderr.write(JSON.stringify(body) + '\n');
    } else {
        io.stderr.write(`launchpad: ${message}\n`);
    }
    return code;
}

export async function main(argv: string[], io: Io): Promise<number> {
    let parsed: ReturnType<
        typeof parseArgs<{ options: typeof OPTION_SPEC; allowPositionals: true }>
    >;
    try {
        parsed = parseArgs({
            args: argv,
            options: OPTION_SPEC,
            allowPositionals: true,
            strict: true,
        });
    } catch (err) {
        const json = argv.includes('--json');
        return reportError(io, json, new UsageError((err as Error).message), []);
    }
    const { values, positionals } = parsed;
    if (values.version) {
        io.stdout.write(`${VERSION}\n`);
        return EXIT.ok;
    }
    if (values.help || positionals.length === 0 || positionals[0] === 'help') {
        io.stdout.write(HELP);
        return EXIT.ok;
    }
    const opts = toOptions(values);
    const ctx: Ctx = { io, out: makeOut(io, opts.json), opts };
    try {
        await dispatch(ctx, positionals);
        return EXIT.ok;
    } catch (err) {
        return reportError(io, opts.json, err, positionals);
    }
}
