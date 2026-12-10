import { Op } from 'sequelize';
import type { AuthUserRegisteredPayload } from '@launchpad/common';
import { User } from '@/db';
import {
    GithubTokenCryptoError,
    type GithubTokenKey,
    githubTokenKeys,
    sealGithubMetadata,
} from '@/utils/github-token-crypto';
import { logger } from '@/utils/logger';

type Github = { token?: unknown } & Record<string, unknown>;

const githubOf = (user: User): Github | null => {
    const github = (user.metadata as { github?: Github } | null)?.github;
    return github && typeof github === 'object' ? github : null;
};

// Seals users.metadata.github.token under the primary key when it is legacy plaintext or
// sealed under an older key. Returns true when the row was rewritten. Never logs the value.
export const resealUserGithubToken = async (
    user: User,
    keys: GithubTokenKey[] = githubTokenKeys(),
): Promise<boolean> => {
    const github = githubOf(user);
    if (!github) return false;
    const { github: sealed, changed } = sealGithubMetadata(github, keys);
    if (!changed) return false;
    const previous = user.metadata;
    user.metadata = { ...user.metadata, github: sealed };
    try {
        user.changed('metadata', true);
        await user.save({ fields: ['metadata'] });
    } catch (error) {
        // Leave the in-memory row as it was so a failed write never half-applies.
        user.metadata = previous;
        throw error;
    }
    return true;
};

// Lazy path for request handlers: a failure must never break the read that triggered it.
export const resealUserGithubTokenQuietly = async (user: User): Promise<void> => {
    try {
        await resealUserGithubToken(user);
    } catch (error) {
        logger.warn(
            {
                userId: user.id,
                reason: error instanceof GithubTokenCryptoError ? error.message : 'write failed',
            },
            'Could not reseal the stored GitHub token',
        );
    }
};

export const userRegisteredPayload = (user: User): AuthUserRegisteredPayload => ({
    id: user.id,
    email: user.email,
    user_name: user.user_name,
    created_at: user.created_at,
    infra_id: user.infra_id || [],
    role: user.role,
    updated_at: user.updated_at,
    metadata: user.metadata || {},
    invited_by: user.id,
});

export interface GithubTokenBackfillResult {
    scanned: number;
    resealed: number;
    alreadySealed: number;
    failed: number;
    republished: number;
}

export interface GithubTokenBackfillOptions {
    keys?: GithubTokenKey[];
    batchSize?: number;
    // Re-emits auth.user.registered for every GitHub user so each mirror (user-service,
    // application-, infrastructure- and payment-service) overwrites its plaintext copy.
    republish?: (payload: AuthUserRegisteredPayload) => void;
    flush?: () => Promise<void>;
}

// Idempotent: a second run reseals nothing and only republishes. Keyset-paginated by id.
export const backfillGithubTokens = async (
    options: GithubTokenBackfillOptions = {},
): Promise<GithubTokenBackfillResult> => {
    const keys = options.keys ?? githubTokenKeys();
    const batchSize = options.batchSize ?? 200;
    const result: GithubTokenBackfillResult = {
        scanned: 0,
        resealed: 0,
        alreadySealed: 0,
        failed: 0,
        republished: 0,
    };
    let lastId: string | null = null;
    for (;;) {
        const batch: User[] = await User.findAll({
            where: lastId ? { id: { [Op.gt]: lastId } } : {},
            order: [['id', 'ASC']],
            limit: batchSize,
        });
        if (batch.length === 0) break;
        lastId = batch[batch.length - 1].id;
        for (const user of batch) {
            if (!githubOf(user)) continue;
            result.scanned += 1;
            try {
                if (await resealUserGithubToken(user, keys)) result.resealed += 1;
                else result.alreadySealed += 1;
            } catch (error) {
                result.failed += 1;
                logger.error(
                    {
                        userId: user.id,
                        reason:
                            error instanceof GithubTokenCryptoError
                                ? error.message
                                : 'write failed',
                    },
                    'GitHub token backfill failed for user',
                );
                continue;
            }
            if (options.republish) {
                options.republish(userRegisteredPayload(user));
                result.republished += 1;
            }
        }
        if (options.flush) await options.flush();
    }
    return result;
};
