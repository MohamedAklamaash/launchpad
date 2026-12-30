import type { Transaction } from 'sequelize';
import { AuthIdentity, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { emailEquals } from '@/utils/invited-user-email';
import { logger } from '@/utils/logger';
import { BaseService } from '@/service/invited-users/invited-user.base.service';
import type { OAuthIdentity, OAuthProvider, OAuthTokens } from './provider';
import { buildSourceConnection, publishSourceConnection } from './source-connection';

export type OAuthLinkErrorCode = 'oauth_in_use' | 'oauth_other_account' | 'link_no_account';

export class OAuthLinkError extends Error {
    constructor(
        readonly code: OAuthLinkErrorCode,
        message: string,
    ) {
        super(message);
    }
}

type Credential = { table: 'users'; row: User } | { table: 'invited_users'; row: InvitedUser };

export class OAuthLinkService extends BaseService {
    public async link(
        subject: string,
        provider: OAuthProvider,
        identity: OAuthIdentity,
        tokens: OAuthTokens,
    ): Promise<void> {
        const credential = await sequelize.transaction(async (transaction) => {
            await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
                replacements: { key: `oauth-link:${provider.id}:${identity.sub}` },
                transaction,
            });
            const found = await this.credentialFor(subject, transaction);
            await this.assertFree(found, provider, identity, transaction);
            await this.bind(found, provider, identity, transaction);
            return found;
        });
        publishSourceConnection(
            credential.row,
            credential.table,
            buildSourceConnection(provider, identity, tokens),
        );
    }

    private async credentialFor(subject: string, transaction: Transaction): Promise<Credential> {
        const user = await User.findByPk(subject, { transaction });
        if (user) return { table: 'users', row: user };
        const invited = await InvitedUser.findByPk(subject, { transaction });
        if (invited?.email_verified_at) return { table: 'invited_users', row: invited };
        throw new OAuthLinkError('link_no_account', 'No signed-in account to connect to.');
    }

    private async assertFree(
        credential: Credential,
        provider: OAuthProvider,
        identity: OAuthIdentity,
        transaction: Transaction,
    ): Promise<void> {
        const { row } = credential;
        const mine = await AuthIdentity.findOne({
            where: { provider: provider.id, credential_id: row.id },
            transaction,
        });
        if (mine && mine.subject !== identity.sub) {
            throw new OAuthLinkError(
                'oauth_other_account',
                `This account is already linked to a different ${provider.label} account.`,
            );
        }
        if (await this.heldByAnotherRow(row.id, provider, identity, transaction)) {
            logger.warn(
                { oauthLinkRefused: { credentialId: row.id, provider: provider.id } },
                'Refused to link: that identity or its verified email belongs to another Launchpad account',
            );
            throw new OAuthLinkError(
                'oauth_in_use',
                `That ${provider.label} account is already used by another Launchpad account.`,
            );
        }
    }

    private async heldByAnotherRow(
        rowId: string,
        provider: OAuthProvider,
        identity: OAuthIdentity,
        transaction: Transaction,
    ): Promise<boolean> {
        const bound = await AuthIdentity.findOne({
            where: { provider: provider.id, subject: identity.sub },
            transaction,
        });
        if (bound && bound.credential_id !== rowId) return true;
        const [userByEmail, invitedByEmail] = await Promise.all([
            User.findOne({ where: emailEquals(identity.email), transaction }),
            InvitedUser.findOne({ where: emailEquals(identity.email), transaction }),
        ]);
        if (userByEmail && userByEmail.id !== rowId) return true;
        return Boolean(
            invitedByEmail && invitedByEmail.email_verified_at && invitedByEmail.id !== rowId,
        );
    }

    private async bind(
        credential: Credential,
        provider: OAuthProvider,
        identity: OAuthIdentity,
        transaction: Transaction,
    ): Promise<void> {
        const { row } = credential;
        const existing = await AuthIdentity.findOne({
            where: { provider: provider.id, credential_id: row.id },
            transaction,
        });
        if (existing) return;
        await AuthIdentity.create(
            {
                provider: provider.id,
                subject: identity.sub,
                credential_table: credential.table,
                credential_id: row.id,
                email: row.email,
            },
            { transaction },
        );
    }
}
