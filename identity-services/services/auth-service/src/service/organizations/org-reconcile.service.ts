import { Op, QueryTypes } from 'sequelize';
import { Membership, Organization } from '@/db';
import { sequelize } from '@/db/sequalize';
import { env } from '@/config/env';
import { ORG_ROLE } from '@/types/org-role';
import { logger } from '@/utils/logger';
import {
    enqueueMembershipChanged,
    enqueueMembershipRemoved,
    enqueueOrgCreated,
} from './org-event-outbox.service';

const BATCH_SIZE = 200;
const RECONCILE_LOCK_KEY = 7_203_002;
const FIRST_RUN_DELAY_MS = 10 * 60 * 1000;
const HOUR_MS = 60 * 60 * 1000;

export interface ReconcileResult {
    status: 'done' | 'busy';
    organizations: number;
    events: number;
    inconsistent: number;
}

interface BatchResult {
    busy: boolean;
    lastId: string | null;
    organizations: number;
    events: number;
    inconsistent: number;
}

const announceBatch = (afterId: string | null): Promise<BatchResult> =>
    sequelize.transaction(async (transaction) => {
        const empty = { lastId: null, organizations: 0, events: 0, inconsistent: 0 };
        const [lock] = await sequelize.query<{ locked: boolean }>(
            'SELECT pg_try_advisory_xact_lock(:key) AS locked',
            { replacements: { key: RECONCILE_LOCK_KEY }, type: QueryTypes.SELECT, transaction },
        );
        if (!lock?.locked) return { busy: true, ...empty };

        const organizations = await Organization.findAll({
            where: afterId ? { id: { [Op.gt]: afterId } } : {},
            attributes: ['id', 'owner_account_id'],
            order: [['id', 'ASC']],
            limit: BATCH_SIZE,
            transaction,
        });
        if (organizations.length === 0) return { busy: false, ...empty };

        const memberships = await Membership.findAll({
            where: { organization_id: { [Op.in]: organizations.map((org) => org.id) } },
            order: [
                ['organization_id', 'ASC'],
                ['account_id', 'ASC'],
            ],
            transaction,
        });

        let events = 0;
        let inconsistent = 0;
        for (const org of organizations) {
            const members = memberships.filter((m) => m.organization_id === org.id);
            const owner = members.find(
                (m) =>
                    m.account_id === org.owner_account_id &&
                    m.removed_at === null &&
                    m.role === ORG_ROLE.OWNER,
            );
            if (owner) {
                await enqueueOrgCreated(transaction, {
                    organization_id: org.id,
                    owner_account_id: owner.account_id,
                    version: owner.version,
                });
                events += 1;
            } else {
                inconsistent += 1;
                logger.warn(
                    { orgReconcile: { organizationId: org.id } },
                    'organization has no active owner membership matching owner_account_id; its org.created is not re-announced',
                );
            }
            for (const member of members) {
                if (member === owner) continue;
                if (member.removed_at === null) {
                    await enqueueMembershipChanged(transaction, {
                        organization_id: org.id,
                        account_id: member.account_id,
                        role: member.role,
                        version: member.version,
                    });
                } else {
                    await enqueueMembershipRemoved(transaction, {
                        organization_id: org.id,
                        account_id: member.account_id,
                        version: member.version,
                    });
                }
                events += 1;
            }
        }
        return {
            busy: false,
            lastId: organizations[organizations.length - 1]!.id,
            organizations: organizations.length,
            events,
            inconsistent,
        };
    });

export const reconcileOrganizations = async (): Promise<ReconcileResult> => {
    const result: ReconcileResult = {
        status: 'done',
        organizations: 0,
        events: 0,
        inconsistent: 0,
    };
    let afterId: string | null = null;
    for (;;) {
        const batch = await announceBatch(afterId);
        if (batch.busy) return { ...result, status: 'busy' };
        result.organizations += batch.organizations;
        result.events += batch.events;
        result.inconsistent += batch.inconsistent;
        if (batch.lastId === null) return result;
        afterId = batch.lastId;
    }
};

let timer: NodeJS.Timeout | null = null;

const runScheduled = async (intervalMs: number): Promise<void> => {
    try {
        const result = await reconcileOrganizations();
        logger.info({ orgReconcile: result }, 'org membership reconcile pass enqueued');
    } catch (error) {
        logger.error({ err: error }, 'org membership reconcile pass failed');
    }
    if (timer === null) return;
    timer = setTimeout(() => void runScheduled(intervalMs), intervalMs);
    timer.unref();
};

export const startOrgReconciler = (
    intervalHours: number = env.ORG_RECONCILE_INTERVAL_HOURS,
    firstRunDelayMs: number = FIRST_RUN_DELAY_MS,
): boolean => {
    if (timer !== null || intervalHours <= 0) return false;
    const intervalMs = intervalHours * HOUR_MS;
    timer = setTimeout(() => void runScheduled(intervalMs), firstRunDelayMs);
    timer.unref();
    return true;
};

export const stopOrgReconciler = (): void => {
    if (timer) clearTimeout(timer);
    timer = null;
};
