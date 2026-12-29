import {
    configPath,
    DEFAULT_API_URL,
    LaunchpadClient,
    readConfig,
    removeConfig,
    UsageError,
    writeConfig,
} from 'launchpad-api-client';
import { clientFor, resolveApiUrl, VERSION, type Ctx } from './context';
import { readSecret } from './io';

const TOKEN_FORMAT = /^lpt_[A-Za-z0-9_-]{43}$/;

async function obtainToken(ctx: Ctx): Promise<string> {
    const token =
        ctx.opts.token || ctx.io.env.LAUNCHPAD_TOKEN || (await readSecret(ctx.io, 'API token: '));
    if (!TOKEN_FORMAT.test(token)) {
        throw new UsageError(
            'That does not look like a Launchpad token (lpt_ followed by 43 characters).',
        );
    }
    return token;
}

export async function login(ctx: Ctx): Promise<void> {
    const token = await obtainToken(ctx);
    const file = configPath(ctx.io.env);
    const stored = await readConfig(file);
    const apiUrl = resolveApiUrl(ctx, stored.apiUrl);
    const client = new LaunchpadClient({
        apiUrl,
        token,
        insecureHttp: ctx.opts.insecureHttp,
        fetchImpl: ctx.io.fetchImpl,
        userAgent: `launchpad-ts/${VERSION}`,
    });
    const me = await client.self();
    await writeConfig(file, {
        token,
        apiUrl: client.apiUrl === DEFAULT_API_URL ? undefined : client.apiUrl,
    });
    ctx.out.line(
        `Logged in as ${me.user.email} (token "${me.token.name}", scope ${me.token.scope}).`,
    );
    ctx.out.line(`Saved to ${file}`);
    ctx.out.data({ ok: true, user: me.user, token: me.token, organization: me.organization });
}

export async function logout(ctx: Ctx): Promise<void> {
    const removed = await removeConfig(configPath(ctx.io.env));
    ctx.out.line(
        removed
            ? 'Removed the stored token. Revoke it in Settings > API tokens if it should stop working everywhere.'
            : 'No stored token.',
    );
    ctx.out.data({ ok: true, removed });
}

export async function whoami(ctx: Ctx): Promise<void> {
    const me = await (await clientFor(ctx)).self();
    ctx.out.line(`${me.user.user_name} <${me.user.email}>`);
    ctx.out.line(
        `token: ${me.token.name} (scope ${me.token.scope}, expires ${me.token.expires_at ?? 'never'})`,
    );
    ctx.out.line(
        me.organization
            ? `organization: ${me.organization.name} (role ${me.organization.role})`
            : 'organization: none',
    );
    ctx.out.data(me);
}

export async function orgs(ctx: Ctx): Promise<void> {
    const me = await (await clientFor(ctx)).self();
    const org = me.organization;
    ctx.out.line(org ? `${org.id}  ${org.name}  (role ${org.role})` : 'No organization.');
    ctx.out.data({ organizations: org ? [org] : [] });
}
