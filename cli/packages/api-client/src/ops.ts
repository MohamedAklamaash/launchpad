import type { LaunchpadClient } from './client';
import { ApiError, UsageError } from './errors';
import type { AppListEntry, Deployment } from './types';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface ResolvedApp {
    id: string;
    name: string;
    status: string;
}

export async function listAllApplications(
    client: LaunchpadClient,
    infrastructureId?: string,
): Promise<AppListEntry[]> {
    const infras = (await client.listInfrastructures()).filter(
        (i) => infrastructureId === undefined || i.id === infrastructureId,
    );
    if (infrastructureId !== undefined && infras.length === 0) {
        throw new ApiError(404, `Infrastructure ${infrastructureId} not found`);
    }
    const out: AppListEntry[] = [];
    for (const infra of infras) {
        const apps = await client.listApplications(infra.id);
        for (const app of apps) {
            out.push({ ...app, infrastructure_id: infra.id, infrastructure_name: infra.name });
        }
    }
    return out;
}

export async function resolveApp(client: LaunchpadClient, ref: string): Promise<ResolvedApp> {
    if (UUID.test(ref)) {
        const app = await client.getApplication(ref);
        return { id: ref, name: app.name, status: app.status };
    }
    const all = await listAllApplications(client);
    let matches = all.filter((a) => a.name === ref);
    if (matches.length === 0) {
        matches = all.filter((a) => a.name.toLowerCase() === ref.toLowerCase());
    }
    if (matches.length === 0) throw new ApiError(404, `No application named "${ref}"`);
    if (matches.length > 1) {
        const lines = matches.map((a) => `  ${a.id}  ${a.name}  (${a.infrastructure_name})`);
        throw new UsageError(
            `"${ref}" matches ${matches.length} applications. Use an id:\n${lines.join('\n')}`,
        );
    }
    const [match] = matches;
    return { id: match!.id, name: match!.name, status: match!.status };
}

export function usesRetry(status: string): boolean {
    return status === 'FAILED';
}

export function pickRollbackTarget(deployments: Deployment[], to?: string): Deployment {
    if (to !== undefined) {
        const found = deployments.find((d) => d.id === to);
        if (!found) throw new ApiError(404, `Deployment ${to} not found for this application`);
        if (!found.rollback_addressable) {
            throw new UsageError(`Deployment ${to} cannot be rolled back to (no pinned image).`);
        }
        return found;
    }
    const previous = deployments.slice(1).find((d) => d.rollback_addressable);
    if (!previous) throw new ApiError(404, 'No earlier successful deployment to roll back to');
    return previous;
}

export function describeDeployment(d: Deployment): string {
    const sha = d.commit_sha ? d.commit_sha.slice(0, 7) : 'no commit';
    return `${d.id} (${sha}, ${d.created_at})`;
}

export function withoutEnvs<T extends { envs?: unknown }>(detail: T): T {
    const copy = { ...detail };
    delete copy.envs;
    return copy;
}
