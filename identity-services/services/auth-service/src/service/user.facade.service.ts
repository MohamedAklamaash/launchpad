import { Transaction } from 'sequelize';
import { githubHttpClient } from '@/utils/http-client';
import { InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { env } from '@/config/env';
import {
    GithubCallbackInput,
    GithubUserUpsertInput,
    GithubTokenResponse,
    GithubUserResponse,
    GithubEmail,
} from '@/types/auth.user.types';
import { PublishUserRegistered } from '@/messaging/producer/user-created.message';
import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { USER_ROLE } from '@/types/auth.invited_user.types';
import { verifySessionToken } from '@/utils/handle-token';
import { HttpError } from '@launchpad/common';
import { logger } from '@/utils/logger';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { emailEquals } from '@/utils/invited-user-email';
import { retireUnverifiedSelfSignups } from '@/service/credentials/retire-unverified-signups';
import { toPublicMetadata } from '@/utils/public-metadata';
import { githubTokenKeys, sealGithubToken } from '@/utils/github-token-crypto';
import { GithubLinkService } from '@/service/github-link.service';
import { resealUserGithubTokenQuietly } from '@/service/github-token-backfill.service';
import {
    ensurePersonalOrganization,
    type PersonalOrgOwner,
} from '@/service/organizations/personal-org.service';

const NOREPLY_SUFFIX = '@users.noreply.github.com';

const storedGithubId = (user: User): string | null => {
    const github = (user.metadata as { github?: { id?: unknown } } | null)?.github;
    return github?.id === undefined || github.id === null ? null : String(github.id);
};

export class UserFacadeService extends BaseService {
    private clientId = env.GITHUB_CLIENT_ID;
    private clientSecret = env.GITHUB_CLIENT_SECRET;
    private redirectUri = env.GITHUB_REDIRECT_URI;
    private linkService = new GithubLinkService();

    public getAuthUrl(state: string, redirectUri: string = this.redirectUri): string {
        const params = new URLSearchParams({
            client_id: this.clientId,
            redirect_uri: redirectUri,
            scope: 'repo read:org user:email',
            state,
        });
        return `${env.GITHUB_WEB_URL}/login/oauth/authorize?${params.toString()}`;
    }

    public async getUserFromToken(token: string) {
        const payload = verifySessionToken(token);
        const user = await User.findByPk(payload.sub);

        if (!user) return this.getPasswordAccountFromId(payload.sub);
        await resealUserGithubTokenQuietly(user);

        return {
            id: user.id,
            email: user.email,
            user_name: user.user_name,
            role: user.role,
            profile_url: user.profile_url,
            infra_id: user.infra_id || [],
            metadata: toPublicMetadata(user.metadata),
            has_password: false,
            created_at: user.created_at,
            updated_at: user.updated_at,
        };
    }

    private async getPasswordAccountFromId(id: string) {
        const account = await InvitedUser.findByPk(id);
        if (!account || !account.email_verified_at) {
            throw new Error('User not found');
        }
        await resealUserGithubTokenQuietly(account);
        return {
            id: account.id,
            email: account.email,
            user_name: account.user_name,
            role: account.role,
            profile_url: undefined,
            infra_id: account.infra_id || [],
            metadata: toPublicMetadata(account.metadata ?? {}),
            has_password: true,
            created_at: account.created_at,
            updated_at: account.updated_at,
        };
    }

    private async resolveVerifiedEmail(
        token: string,
        publicEmail: string | null,
    ): Promise<string | null> {
        try {
            const emailsRes = await githubHttpClient.get(`${env.GITHUB_API_URL}/user/emails`, {
                headers: {
                    Authorization: `Bearer ${token}`,
                    Accept: 'application/vnd.github+json',
                    'X-GitHub-Api-Version': '2026-03-10',
                },
            });
            const verified = (emailsRes.data as GithubEmail[]).filter((e) => e.verified);
            const primary = verified.find((e) => e.primary);
            if (primary) return primary.email;
            const publicMatch = publicEmail
                ? verified.find((e) => normalizeEmail(e.email) === normalizeEmail(publicEmail))
                : undefined;
            return publicMatch?.email ?? null;
        } catch (error) {
            logger.warn(
                { error },
                'Could not read GitHub verified emails; treating the account as having no verified email',
            );
            return null;
        }
    }

    public async handleCallback(input: GithubCallbackInput) {
        const { code, redirectUri = this.redirectUri } = input;
        const tokenRes = await githubHttpClient.post(
            `${env.GITHUB_WEB_URL}/login/oauth/access_token`,
            {
                client_id: this.clientId,
                client_secret: this.clientSecret,
                code,
                redirect_uri: redirectUri,
            },
            { headers: { Accept: 'application/json' } },
        );

        const token = (tokenRes.data as GithubTokenResponse).access_token;
        if (!token) throw new Error('Failed to get GitHub token');

        const userRes = await githubHttpClient.get(`${env.GITHUB_API_URL}/user`, {
            headers: {
                Authorization: `Bearer ${token}`,
                Accept: 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2026-03-10',
            },
        });

        const {
            login: username,
            id: github_id,
            avatar_url,
            email,
        } = userRes.data as GithubUserResponse;
        const githubIdStr = String(github_id);

        const resolvedEmail = await this.resolveVerifiedEmail(token, email);

        return { token, username, github_id: githubIdStr, avatar_url, email: resolvedEmail };
    }

    private async bindLegacyUserByEmail(
        githubData: GithubUserUpsertInput,
        email: string,
        transaction: Transaction,
    ): Promise<User | null> {
        const byEmail = await User.findOne({
            where: { email },
            transaction,
            lock: Transaction.LOCK.UPDATE,
        });
        if (!byEmail) return null;
        if (storedGithubId(byEmail) === null) return byEmail;

        logger.warn(
            {
                githubEmailConflict: {
                    email: normalizeEmail(email),
                    existingUserId: byEmail.id,
                    incomingGithubId: githubData.github_id,
                },
            },
            'Refused GitHub login: email belongs to a User bound to a different GitHub id - needs manual review',
        );
        throw new HttpError(
            409,
            'This email is already linked to a different GitHub account. Contact support.',
        );
    }

    private async prepareVerifiedEmail(email: string, transaction: Transaction): Promise<void> {
        await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
            replacements: { key: `account-link:${accountIdForEmail(email)}` },
            transaction,
        });
        await retireUnverifiedSelfSignups(email, transaction);
    }

    private async assertNoPasswordAccountHolds(
        email: string,
        transaction: Transaction,
    ): Promise<void> {
        const invited = await InvitedUser.findOne({ where: emailEquals(email), transaction });
        if (!invited?.email_verified_at) return;
        throw new HttpError(
            409,
            'This email already has a Launchpad account that signs in with email and password. Sign in that way, or with Google, then connect GitHub in Settings.',
            { code: 'account_exists' },
        );
    }

    private async ensureOrgForLogin(owner: PersonalOrgOwner): Promise<void> {
        if (!env.ORGS_ENABLED) return;
        try {
            await ensurePersonalOrganization(owner);
        } catch (error) {
            logger.error({ error, userId: owner.id }, 'Failed to ensure personal org at login');
        }
    }

    private canReplacePlaceholderEmail(user: User): boolean {
        if (user.email.endsWith('@github.com')) return true;
        return user.email.endsWith(NOREPLY_SUFFIX) && user.account_id === null;
    }

    public async upsertUser(githubData: GithubUserUpsertInput) {
        const { response, owner } = await sequelize.transaction(async (transaction) => {
            if (githubData.email) await this.prepareVerifiedEmail(githubData.email, transaction);

            let user = await User.findOne({
                where: sequelize.where(
                    sequelize.cast(sequelize.json('metadata.github.id'), 'text'),
                    githubData.github_id,
                ),
                transaction,
            });

            if (!user) {
                const linked = await this.linkService.signInLinkedPasswordAccount(
                    githubData,
                    transaction,
                );
                if (linked) return linked;
            }

            if (!user && githubData.email) {
                user = await this.bindLegacyUserByEmail(githubData, githubData.email, transaction);
            }

            const githubMetadata = {
                id: githubData.github_id,
                token: sealGithubToken(githubData.token, githubTokenKeys()),
                profile_url: githubData.avatar_url,
                email: githubData.email,
                username: githubData.username,
            };

            if (user) {
                user.metadata = {
                    ...(user.metadata || {}),
                    github: githubMetadata,
                };
                user.profile_url = githubData.avatar_url;
                if (githubData.email && this.canReplacePlaceholderEmail(user)) {
                    await this.assertNoPasswordAccountHolds(githubData.email, transaction);
                    user.email = githubData.email;
                }
                await user.save({ transaction });
            } else {
                if (githubData.email) {
                    await this.assertNoPasswordAccountHolds(githubData.email, transaction);
                }
                user = await User.create(
                    {
                        user_name: githubData.username,
                        profile_url: githubData.avatar_url,
                        email: githubData.email ?? `${githubData.github_id}${NOREPLY_SUFFIX}`,
                        role: USER_ROLE.SUPER_ADMIN,
                        infra_id: [],
                        metadata: {
                            github: githubMetadata,
                        },
                    },
                    { transaction },
                );
            }

            PublishUserRegistered({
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

            const accountId =
                user.account_id ??
                (await linkAccountForVerifiedIdentity({
                    email: user.email,
                    displayName: user.user_name,
                    table: 'users',
                    rowId: user.id,
                    transaction,
                }));

            const refreshTokenRecord = await this.createRefreshToken(user.id, transaction);

            return {
                owner: { id: user.id, account_id: accountId, user_name: user.user_name },
                response: this.buildAuthResponse(user, refreshTokenRecord.token_id, undefined, {
                    accountId,
                    orgId: refreshTokenRecord.active_org_id,
                }),
            };
        });

        await this.ensureOrgForLogin(owner);
        return response;
    }
}
