import {
    ApiError,
    describeDeployment,
    listAllApplications,
    NetworkError,
    pickRollbackTarget,
    resolveApp,
    UsageError,
    usesRetry,
    withoutEnvs,
    type LaunchpadClient,
    type LogEvent,
    type ResolvedApp,
} from 'launchpad-api-client';
import { clientFor, positiveInt, type Ctx } from './context';
import { confirm, sleep } from './io';
import { cell, table } from './output';

export async function infraList(ctx: Ctx): Promise<void> {
    const infras = await (await clientFor(ctx)).listInfrastructures();
    const rows = infras.map((i) => [
        i.id,
        i.name,
        cell(i.cloud_provider),
        cell(i.compute_type),
        cell(i.status),
        cell(i.region),
    ]);
    ctx.out.line(table(rows, ['ID', 'NAME', 'PROVIDER', 'COMPUTE', 'STATUS', 'REGION']));
    ctx.out.data(infras);
}

export async function appsList(ctx: Ctx): Promise<void> {
    const apps = await listAllApplications(await clientFor(ctx), ctx.opts.infra);
    const rows = apps.map((a) => [
        a.id,
        a.name,
        a.infrastructure_name,
        a.status,
        cell(a.health_state),
        cell(a.updated_at),
    ]);
    ctx.out.line(table(rows, ['ID', 'NAME', 'INFRA', 'STATUS', 'HEALTH', 'UPDATED']));
    ctx.out.data(apps);
}

export async function appsStatus(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    const detail = withoutEnvs(await client.getApplication(app.id));
    ctx.out.line(`${detail.name} (${detail.id})`);
    ctx.out.line(`status:  ${detail.status}`);
    ctx.out.line(`health:  ${cell(detail.health_state)} (${cell(detail.health_reason)})`);
    ctx.out.line(`url:     ${cell(detail.host_url)}`);
    if (detail.install_command) ctx.out.line(`install: ${detail.install_command}`);
    if (detail.build_command) ctx.out.line(`build:   ${detail.build_command}`);
    if (detail.start_command) ctx.out.line(`start:   ${detail.start_command}`);
    if (detail.error_message) ctx.out.line(`error:   ${detail.error_message}`);
    if (detail.failure_hint) {
        ctx.out.line(`reason:  ${detail.failure_hint.reason}`);
        const steps = detail.failure_hint.steps?.length
            ? detail.failure_hint.steps
            : [detail.failure_hint.next_step];
        ctx.out.line('how to fix:');
        steps.forEach((step, i) => ctx.out.line(`  ${i + 1}. ${step}`));
        if (detail.failure_hint.snippet)
            ctx.out.line(
                `${detail.failure_hint.snippet.title}:\n${detail.failure_hint.snippet.code}`,
            );
    }
    ctx.out.data(detail);
}

export async function appsFixes(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    const list = await client.fixProposals(app.id);
    if (list.proposals.length === 0) ctx.out.line('No fixes to propose for this repository.');
    for (const fix of list.proposals) {
        ctx.out.line(`${fix.id}: ${fix.title}`);
        ctx.out.line(`  ${fix.explanation}`);
        fix.files.forEach((f) => ctx.out.line(`  ${f.status} ${f.path} (${f.mode})`));
    }
    if (list.proposals.length > 0)
        ctx.out.line(
            'Open the pull request from the application page in the dashboard; it needs a signed-in session, not an API token.',
        );
    ctx.out.data(list);
}

function printEvents(ctx: Ctx, events: LogEvent[]): void {
    for (const e of events) {
        ctx.out.line(`${e.timestamp} ${e.message}`);
        ctx.out.data({ timestamp: e.timestamp, message: e.message });
    }
}

async function followLogs(
    ctx: Ctx,
    client: LaunchpadClient,
    app: ResolvedApp,
    startCursor: string | null,
): Promise<void> {
    const env = ctx.io.env;
    const interval = Number(env.LAUNCHPAD_FOLLOW_INTERVAL_MS ?? 2000);
    const maxPolls = env.LAUNCHPAD_FOLLOW_MAX_POLLS
        ? Number(env.LAUNCHPAD_FOLLOW_MAX_POLLS)
        : Infinity;
    let cursor = startCursor ?? undefined;
    let failures = 0;
    for (let poll = 0; poll < maxPolls && !ctx.io.signal?.aborted; poll++) {
        await sleep(interval, ctx.io.signal);
        if (ctx.io.signal?.aborted) break;
        try {
            const page = await client.logs(app.id, { cursor, container: ctx.opts.container });
            printEvents(ctx, page.events);
            cursor = page.next_cursor ?? cursor;
            failures = 0;
        } catch (err) {
            if (err instanceof ApiError && err.status === 429) {
                await sleep(Math.min(err.retryAfter ?? 5, 60) * 1000, ctx.io.signal);
            } else if (err instanceof NetworkError && ++failures < 3) {
                continue;
            } else {
                throw err;
            }
        }
    }
}

export async function appsLogs(ctx: Ctx, ref: string): Promise<void> {
    const lines = positiveInt(ctx.opts.lines, 'lines', 1000, 100);
    const minutes = positiveInt(ctx.opts.minutes, 'minutes', 60, 15);
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    const page = await client.logs(app.id, {
        minutes,
        container: ctx.opts.container,
        previous: ctx.opts.previous || undefined,
    });
    printEvents(ctx, page.events.slice(-lines));
    if (ctx.opts.follow) await followLogs(ctx, client, app, page.next_cursor);
}

interface Plan {
    verb: string;
    describe: string;
    run: () => Promise<Record<string, unknown>>;
    extra?: Record<string, unknown>;
}

async function execute(ctx: Ctx, app: ResolvedApp, action: string, plan: Plan): Promise<void> {
    ctx.out.line(`${plan.verb} ${app.name} (${app.id}): ${plan.describe}`);
    const result = await plan.run();
    ctx.out.line(`Queued. Check progress with: launchpad apps status ${app.id}`);
    ctx.out.data({ action, application: { id: app.id, name: app.name }, ...plan.extra, result });
}

export async function appsDeploy(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    await execute(ctx, app, 'deploy', {
        verb: 'Deploying',
        describe: 'building and deploying the latest commit',
        run: () => client.deploy(app.id),
    });
}

export async function appsRedeploy(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    const retry = usesRetry(app.status);
    await execute(ctx, app, 'redeploy', {
        verb: 'Redeploying',
        describe: retry
            ? 'status is FAILED, retrying the failed deployment'
            : `status is ${app.status}, queueing a new deployment`,
        run: () => (retry ? client.retry(app.id) : client.deploy(app.id)),
        extra: { mode: retry ? 'retry' : 'deploy' },
    });
}

export async function appsSleep(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    await execute(ctx, app, 'sleep', {
        verb: 'Sleeping',
        describe: 'scaling to zero until woken (the app stops serving requests)',
        run: () => client.sleep(app.id),
    });
}

export async function appsWake(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    await execute(ctx, app, 'wake', {
        verb: 'Waking',
        describe: 'scaling back up',
        run: () => client.wake(app.id),
    });
}

async function confirmRollback(ctx: Ctx, summary: string): Promise<void> {
    if (ctx.opts.yes) return;
    if (ctx.io.interactive && !ctx.out.json) {
        if (await confirm(ctx.io, `${summary}. Continue?`)) return;
        throw new UsageError('Rollback cancelled.');
    }
    throw new UsageError('Rollback changes what is live. Re-run with --yes to confirm.');
}

export async function appsRollback(ctx: Ctx, ref: string): Promise<void> {
    const client = await clientFor(ctx);
    const app = await resolveApp(client, ref);
    const target = pickRollbackTarget(await client.listDeployments(app.id), ctx.opts.to);
    const summary = `Roll ${app.name} back to deployment ${describeDeployment(target)}`;
    ctx.out.line(summary);
    ctx.out.line(
        'This reuses the image already built for that deployment and pauses auto-deploy on push.',
    );
    await confirmRollback(ctx, summary);
    await execute(ctx, app, 'rollback', {
        verb: 'Rolling back',
        describe: `to ${target.id}`,
        run: () => client.rollback(app.id, target.id),
        extra: { deployment_id: target.id },
    });
}
