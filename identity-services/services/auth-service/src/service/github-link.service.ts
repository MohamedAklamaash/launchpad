import type { Transaction } from 'sequelize';
import { AuthIdentity, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { env } from '@/config/env';
import type { GithubUserUpsertInput } from '@/types/auth.user.types';
import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { PublishUserRegistered } from '@/messaging/producer/user-created.message';
import { githubTokenKeys, sealGithubToken } from '@/utils/github-token-crypto';
import { emailEquals } from '@/utils/invited-user-email';
import { logger } from '@/utils/logger';

const PROVIDER = 'github';

export type GithubLinkErrorCode = 'github_in_use' | 'github_other_account' | 'link_no_account';

export class GithubLinkError extends Error {
    constructor(
        readonly code: GithubLinkErrorCode,
        message: string,
    ) {
        super(message);
    }
}

type Credential = { table: 'users'; row: User } | { table: 'invited_users'; row: InvitedUser };

type GithubMetadata = { id?: unknown; token?: unknown } & Record<string, unknown>;

const githubOf = (row: User | InvitedUser): GithubMetadata | null => {
    const github = (row.metadata as { github?: GithubMetadata } | null)?.github;
    return github && typeof github === 'object' ? github : null;
};

const saveMetadata = async (
    row: User | InvitedUser,
    metadata: Record<string, unknown>,
    transaction: Transaction,
) => {
    row.metadata = metadata;
    const model = row as unknown as User;
    model.changed('metadata', true);
    await model.save({ transaction });
};

const publishRegistered = (credential: Credential) => {
    const { row } = credential;
    PublishUserRegistered({
        id: row.id,
        email: row.email,
        user_name: row.user_name,
        created_at: row.created_at,
        infra_id: credential.table === 'users' ? row.infra_id || [] : [],
        role: row.role,
        ...(credential.table === 'invited_users' ? { roles: {} } : {}),
        updated_at: row.updated_at,
        metadata: row.metadata ?? {},
        invited_by: row.id,
    });
};

export const githubLinkRedirectUri = () => `${env.GITHUB_REDIRECT_URI}/link`;

export class GithubLinkService extends BaseService {
    public async link(subject: string, github: GithubUserUpsertInput): Promise<void> {
        const credential = await sequelize.transaction(async (transaction) => {
            await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
                replacements: { key: `github-link:${github.github_id}` },
                transaction,
            });
            const found = await this.credentialFor(subject, transaction);
            await this.assertGithubFree(found, github, transaction);
            await this.store(found, github, transaction);
            return found;
        });
        publishRegistered(credential);
    }

    public async unlink(subject: string): Promise<void> {
        const credential = await sequelize.transaction(async (transaction) => {
            const found = await this.credentialFor(subject, transaction);
            await this.forget(found, transaction);
            return found;
        });
        publishRegistered(credential);
    }

    public async signInLinkedPasswordAccount(
        github: GithubUserUpsertInput,
        transaction: Transaction,
    ) {
        const identity = await AuthIdentity.findOne({
            where: { provider: PROVIDER, subject: github.github_id },
            transaction,
        });
        if (!identity || identity.credential_table !== 'invited_users') return null;
        const row = await InvitedUser.findByPk(identity.credential_id, { transaction });
        if (!row?.email_verified_at) return null;

        const credential: Credential = { table: 'invited_users', row };
        await this.store(credential, github, transaction);
        const accountId =
            row.account_id ??
            (await linkAccountForVerifiedIdentity({
                email: row.email,
                displayName: row.user_name,
                table: 'invited_users',
                rowId: row.id,
                transaction,
            }));
        const refresh = await this.createRefreshToken(row.id, transaction);
        publishRegistered(credential);
        return {
            owner: { id: row.id, account_id: accountId, user_name: row.user_name },
            response: this.buildAuthResponse(
                { ...row.get(), id: row.id, email: row.email, infra_id: row.infra_id },
                refresh.token_id,
                undefined,
                { accountId, orgId: refresh.active_org_id },
            ),
        };
    }

    private async credentialFor(subject: string, transaction: Transaction): Promise<Credential> {
        const user = await User.findByPk(subject, { transaction });
        if (user) return { table: 'users', row: user };
        const invited = await InvitedUser.findByPk(subject, { transaction });
        if (invited?.email_verified_at) return { table: 'invited_users', row: invited };
        throw new GithubLinkError('link_no_account', 'No signed-in account to link GitHub to.');
    }

    private async assertGithubFree(
        credential: Credential,
        github: GithubUserUpsertInput,
        transaction: Transaction,
    ): Promise<void> {
        const { row } = credential;
        const stored = githubOf(row)?.id;
        if (stored !== undefined && stored !== null && String(stored) !== github.github_id) {
            throw new GithubLinkError(
                'github_other_account',
                'This account is already linked to a different GitHub account.',
            );
        }
        const mine = await AuthIdentity.findOne({
            where: { provider: PROVIDER, credential_id: row.id },
            transaction,
        });
        if (mine && mine.subject !== github.github_id) {
            throw new GithubLinkError(
                'github_other_account',
                'This account is already linked to a different GitHub account.',
            );
        }
        if (await this.heldByAnotherRow(row.id, github, transaction)) {
            logger.warn(
                { githubLinkRefused: { credentialId: row.id, githubId: github.github_id } },
                'Refused to link GitHub: that GitHub account or its verified email belongs to another Launchpad account',
            );
            throw new GithubLinkError(
                'github_in_use',
                'That GitHub account is already used by another Launchpad account.',
            );
        }
    }

    private async heldByAnotherRow(
        rowId: string,
        github: GithubUserUpsertInput,
        transaction: Transaction,
    ): Promise<boolean> {
        const identity = await AuthIdentity.findOne({
            where: { provider: PROVIDER, subject: github.github_id },
            transaction,
        });
        if (identity && identity.credential_id !== rowId) return true;
        const byGithubId = await User.findOne({
            where: sequelize.where(
                sequelize.cast(sequelize.json('metadata.github.id'), 'text'),
                github.github_id,
            ),
            transaction,
        });
        if (byGithubId && byGithubId.id !== rowId) return true;
        if (!github.email) return false;
        const [userByEmail, invitedByEmail] = await Promise.all([
            User.findOne({ where: emailEquals(github.email), transaction }),
            InvitedUser.findOne({ where: emailEquals(github.email), transaction }),
        ]);
        if (userByEmail && userByEmail.id !== rowId) return true;
        return Boolean(
            invitedByEmail && invitedByEmail.email_verified_at && invitedByEmail.id !== rowId,
        );
    }

    private async store(
        credential: Credential,
        github: GithubUserUpsertInput,
        transaction: Transaction,
    ): Promise<void> {
        const { row } = credential;
        const metadata = {
            ...(row.metadata ?? {}),
            github: {
                id: github.github_id,
                token: sealGithubToken(github.token, githubTokenKeys()),
                profile_url: github.avatar_url,
                email: github.email,
                username: github.username,
            },
        };
        await saveMetadata(row, metadata, transaction);
        if (credential.table !== 'invited_users') return;
        const existing = await AuthIdentity.findOne({
            where: { provider: PROVIDER, credential_id: row.id },
            transaction,
        });
        if (existing) return;
        await AuthIdentity.create(
            {
                provider: PROVIDER,
                subject: github.github_id,
                credential_table: 'invited_users',
                credential_id: row.id,
                email: row.email,
            },
            { transaction },
        );
    }

    private async forget(credential: Credential, transaction: Transaction): Promise<void> {
        const { row } = credential;
        const metadata = { ...(row.metadata ?? {}) } as Record<string, unknown>;
        const github = githubOf(row);
        if (credential.table === 'invited_users') {
            delete metadata.github;
            const identity = await AuthIdentity.findOne({
                where: { provider: PROVIDER, credential_id: row.id },
                transaction,
            });
            await identity?.destroy({ transaction });
        } else if (github) {
            metadata.github = Object.fromEntries(
                Object.entries(github).filter(([key]) => key !== 'token'),
            );
        }
        await saveMetadata(row, metadata, transaction);
    }
}
