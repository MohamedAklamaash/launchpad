import { randomBytes } from 'node:crypto';
import type { Transaction } from 'sequelize';
import { HttpError } from '@launchpad/common';
import { AuthIdentity, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { env } from '@/config/env';
import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { retireUnverifiedSelfSignups } from '@/service/credentials/retire-unverified-signups';
import { ensurePersonalOrganization } from '@/service/organizations/personal-org.service';
import { PublishUserRegistered } from '@/messaging/producer/user-created.message';
import { USER_ROLE } from '@/types/auth.invited_user.types';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { emailEquals } from '@/utils/invited-user-email';
import { logger } from '@/utils/logger';
import type { GoogleIdentity } from './google-oidc.service';

const USER_NAME_MAX = 40;
const USER_NAME_ATTEMPTS = 5;

type CredentialTable = 'users' | 'invited_users';

interface ResolvedCredential {
    table: CredentialTable;
    user: User | InvitedUser;
}

const conflict = (message: string) => new HttpError(409, message);

const lockAccount = (email: string, transaction: Transaction) =>
    sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
        replacements: { key: `account-link:${accountIdForEmail(email)}` },
        transaction,
    });

const slug = (value: string): string =>
    value
        .toLowerCase()
        .replace(/[^a-z0-9_.-]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, USER_NAME_MAX);

const userNameCandidates = (identity: GoogleIdentity): string[] => {
    const base = slug(identity.name ?? '') || slug(identity.email.split('@')[0] ?? '') || 'user';
    const suffixed = Array.from(
        { length: USER_NAME_ATTEMPTS },
        () => `${base}-${randomBytes(3).toString('hex')}`,
    );
    return [base, ...suffixed];
};

const freeUserName = async (identity: GoogleIdentity, label: string, transaction: Transaction) => {
    for (const candidate of userNameCandidates(identity)) {
        if (!(await User.findOne({ where: { user_name: candidate }, transaction }))) {
            return candidate;
        }
    }
    throw conflict(`Could not pick a user name for this ${label} account. Contact support.`);
};

export interface ResolvedSignIn {
    response: ReturnType<BaseService['buildAuthResponse']>;
    row: User | InvitedUser;
    table: CredentialTable;
    accountId: string | null;
}

export class GoogleSignInService extends BaseService {
    constructor(
        private readonly provider: string = 'google',
        private readonly label: string = 'Google',
    ) {
        super();
    }

    public async signIn(identity: GoogleIdentity) {
        return (await this.signInResolved(identity)).response;
    }

    public async signInResolved(identity: GoogleIdentity): Promise<ResolvedSignIn> {
        const email = normalizeEmail(identity.email);
        const { credential, response, accountId } = await sequelize.transaction(
            async (transaction) => {
                await lockAccount(email, transaction);
                const resolved = await this.resolveCredential(identity, email, transaction);
                const row = resolved.user;
                const accountId = await this.ensureAccountLink(resolved, email, transaction);
                const refresh = await this.createRefreshToken(row.id, transaction);
                return {
                    credential: resolved,
                    accountId,
                    response: this.buildAuthResponse(
                        { ...row.get(), id: row.id, email: row.email, infra_id: row.infra_id },
                        refresh.token_id,
                        undefined,
                        { accountId, orgId: refresh.active_org_id },
                    ),
                };
            },
        );
        await this.ensureOrgQuietly(credential.user, accountId);
        return { response, row: credential.user, table: credential.table, accountId };
    }

    private async resolveCredential(
        identity: GoogleIdentity,
        email: string,
        transaction: Transaction,
    ): Promise<ResolvedCredential> {
        const known = await this.findByIdentity(identity.sub, transaction);
        if (known) return known;

        const existingUser = await User.findOne({ where: emailEquals(email), transaction });
        if (existingUser) return this.attachToUser(existingUser, identity, email, transaction);

        const existingInvited = await InvitedUser.findOne({
            where: emailEquals(email),
            transaction,
        });
        if (existingInvited?.email_verified_at) {
            return this.attachToVerifiedPasswordRow(existingInvited, identity, email, transaction);
        }

        await retireUnverifiedSelfSignups(email, transaction);
        return this.createUser(identity, email, transaction);
    }

    private async findByIdentity(
        sub: string,
        transaction: Transaction,
    ): Promise<ResolvedCredential | null> {
        const link = await AuthIdentity.findOne({
            where: { provider: this.provider, subject: sub },
            transaction,
        });
        if (!link) return null;
        const user =
            link.credential_table === 'users'
                ? await User.findByPk(link.credential_id, { transaction })
                : await InvitedUser.findByPk(link.credential_id, { transaction });
        if (!user) {
            await link.destroy({ transaction });
            return null;
        }
        if (link.credential_table === 'invited_users' && !(user as InvitedUser).email_verified_at) {
            throw conflict(
                `This ${this.label} account is linked to an email that is not verified yet.`,
            );
        }
        return { table: link.credential_table, user };
    }

    private async assertNoOtherGoogleIdentity(credentialId: string, transaction: Transaction) {
        const other = await AuthIdentity.findOne({
            where: { provider: this.provider, credential_id: credentialId },
            transaction,
        });
        if (other) {
            logger.warn(
                { credentialId },
                `Refused ${this.label} sign-in: the account is already linked to a different ${this.label} account`,
            );
            throw conflict(`This email is already linked to a different ${this.label} account.`);
        }
    }

    private async accountForExistingRow(
        row: User | InvitedUser,
        table: CredentialTable,
        email: string,
        transaction: Transaction,
    ): Promise<string> {
        const expected = accountIdForEmail(email);
        if (row.account_id === expected) return expected;
        const linked =
            row.account_id === null
                ? await linkAccountForVerifiedIdentity({
                      email,
                      displayName: row.user_name,
                      table,
                      rowId: row.id,
                      transaction,
                  })
                : null;
        if (linked) return linked;
        throw conflict(
            'This email belongs to an account that needs manual review. Contact support.',
        );
    }

    private async attachToUser(
        user: User,
        identity: GoogleIdentity,
        email: string,
        transaction: Transaction,
    ): Promise<ResolvedCredential> {
        user.account_id = await this.accountForExistingRow(user, 'users', email, transaction);
        await this.assertNoOtherGoogleIdentity(user.id, transaction);
        await this.recordIdentity(identity, 'users', user.id, email, transaction);
        return { table: 'users', user };
    }

    private async attachToVerifiedPasswordRow(
        row: InvitedUser,
        identity: GoogleIdentity,
        email: string,
        transaction: Transaction,
    ): Promise<ResolvedCredential> {
        row.account_id = await this.accountForExistingRow(row, 'invited_users', email, transaction);
        await this.assertNoOtherGoogleIdentity(row.id, transaction);
        await this.recordIdentity(identity, 'invited_users', row.id, email, transaction);
        return { table: 'invited_users', user: row };
    }

    private async createUser(
        identity: GoogleIdentity,
        email: string,
        transaction: Transaction,
    ): Promise<ResolvedCredential> {
        const user = await User.create(
            {
                user_name: await freeUserName(identity, this.label, transaction),
                profile_url: identity.picture ?? undefined,
                email,
                role: USER_ROLE.SUPER_ADMIN,
                infra_id: [],
                metadata: {},
            },
            { transaction },
        );
        await this.recordIdentity(identity, 'users', user.id, email, transaction);
        PublishUserRegistered({
            id: user.id,
            email: user.email,
            user_name: user.user_name,
            created_at: user.created_at,
            infra_id: [],
            role: user.role,
            updated_at: user.updated_at,
            metadata: {},
            invited_by: user.id,
        });
        return { table: 'users', user };
    }

    private recordIdentity(
        identity: GoogleIdentity,
        table: CredentialTable,
        credentialId: string,
        email: string,
        transaction: Transaction,
    ) {
        return AuthIdentity.create(
            {
                provider: this.provider,
                subject: identity.sub,
                credential_table: table,
                credential_id: credentialId,
                email,
            },
            { transaction },
        );
    }

    private async ensureAccountLink(
        resolved: ResolvedCredential,
        email: string,
        transaction: Transaction,
    ): Promise<string | null> {
        const row = resolved.user;
        if (row.account_id) return row.account_id;
        return linkAccountForVerifiedIdentity({
            email,
            displayName: row.user_name,
            table: resolved.table,
            rowId: row.id,
            transaction,
        });
    }

    private async ensureOrgQuietly(row: User | InvitedUser, accountId: string | null) {
        if (!env.ORGS_ENABLED) return;
        try {
            await ensurePersonalOrganization({
                id: row.id,
                account_id: accountId,
                user_name: row.user_name,
            });
        } catch (error) {
            logger.error({ error, userId: row.id }, 'Failed to ensure personal org at login');
        }
    }
}
