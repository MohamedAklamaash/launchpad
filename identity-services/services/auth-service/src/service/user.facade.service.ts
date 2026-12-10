import { Transaction } from 'sequelize';
import { githubHttpClient } from '@/utils/http-client';
import { User } from '@/db';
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
import { normalizeEmail } from '@/utils/account-id';
import { toPublicMetadata } from '@/utils/public-metadata';
import { githubTokenKeys, sealGithubToken } from '@/utils/github-token-crypto';
import { resealUserGithubTokenQuietly } from '@/service/github-token-backfill.service';
import {
    ensurePersonalOrganization,
    type PersonalOrgOwner,
} from '@/service/organizations/personal-org.service';

const storedGithubId = (user: User): string | null => {
    const github = (user.metadata as { github?: { id?: unknown } } | null)?.github;
    return github?.id === undefined || github.id === null ? null : String(github.id);
};

export class UserFacadeService extends BaseService {
    private clientId = env.GITHUB_CLIENT_ID;
    private clientSecret = env.GITHUB_CLIENT_SECRET;
    private redirectUri = env.GITHUB_REDIRECT_URI;

    public getAuthUrl(state: string): string {
        const params = new URLSearchParams({
            client_id: this.clientId,
            redirect_uri: this.redirectUri,
            scope: 'repo read:org user:email',
            state,
        });
        return `https://github.com/login/oauth/authorize?${params.toString()}`;
    }

    public async getUserFromToken(token: string) {
        const payload = verifySessionToken(token);
        const user = await User.findByPk(payload.sub);

        if (!user) {
            throw new Error('User not found');
        }
        // Lazy reseal: a legacy plaintext token (or one under an older key) is sealed on
        // the next authenticated read, so rows the one-off backfill missed still converge.
        await resealUserGithubTokenQuietly(user);

        return {
            id: user.id,
            email: user.email,
            user_name: user.user_name,
            role: user.role,
            profile_url: user.profile_url,
            infra_id: user.infra_id || [],
            metadata: toPublicMetadata(user.metadata),
            created_at: user.created_at,
            updated_at: user.updated_at,
        };
    }

    public async handleCallback(input: GithubCallbackInput) {
        const { code } = input;
        const tokenRes = await githubHttpClient.post(
            'https://github.com/login/oauth/access_token',
            {
                client_id: this.clientId,
                client_secret: this.clientSecret,
                code,
                redirect_uri: this.redirectUri,
            },
            { headers: { Accept: 'application/json' } },
        );

        const token = (tokenRes.data as GithubTokenResponse).access_token;
        if (!token) throw new Error('Failed to get GitHub token');

        const userRes = await githubHttpClient.get('https://api.github.com/user', {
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

        let resolvedEmail = email;
        if (!resolvedEmail) {
            const emailsRes = await githubHttpClient.get('https://api.github.com/user/emails', {
                headers: {
                    Authorization: `Bearer ${token}`,
                    Accept: 'application/vnd.github+json',
                    'X-GitHub-Api-Version': '2026-03-10',
                },
            });
            const primary = (emailsRes.data as GithubEmail[]).find((e) => e.primary && e.verified);
            resolvedEmail = primary?.email ?? null;
        }

        return { token, username, github_id: githubIdStr, avatar_url, email: resolvedEmail };
    }

    // Only a row with no GitHub id on record (created before the id was stored) may be
    // claimed by email. A row that already belongs to a different GitHub id is never
    // handed to a new GitHub account that happens to hold the same verified email now;
    // users.email is unique, so that case cannot get its own row and is refused.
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

    // Runs after the signup/login transaction commits so the org is never created for an
    // Account link that later rolled back. The owner comes only from the server-side
    // users row and its linked Account, never from the GitHub payload or request. A
    // failure must not block sign-in; the next login or the backfill retries.
    private async ensureOrgForLogin(owner: PersonalOrgOwner): Promise<void> {
        if (!env.ORGS_ENABLED) return;
        try {
            await ensurePersonalOrganization(owner);
        } catch (error) {
            logger.error({ error, userId: owner.id }, 'Failed to ensure personal org at login');
        }
    }

    public async upsertUser(githubData: GithubUserUpsertInput) {
        const { response, owner } = await sequelize.transaction(async (transaction) => {
            let user = await User.findOne({
                where: sequelize.where(
                    sequelize.cast(sequelize.json('metadata.github.id'), 'text'),
                    githubData.github_id,
                ),
                transaction,
            });

            if (!user && githubData.email) {
                user = await this.bindLegacyUserByEmail(githubData, githubData.email, transaction);
            }

            const githubMetadata = {
                id: githubData.github_id,
                // Sealed before it reaches the row or the auth.user.registered event.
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
                // Backfill real email if stored email is the github.com placeholder
                if (githubData.email && user.email.endsWith('@github.com')) {
                    user.email = githubData.email;
                }
                await user.save({ transaction });
            } else {
                user = await User.create(
                    {
                        user_name: githubData.username,
                        profile_url: githubData.avatar_url,
                        email:
                            githubData.email ?? `${githubData.github_id}@users.noreply.github.com`,
                        role: USER_ROLE.SUPER_ADMIN, // GitHub users are SUPER_ADMIN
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

            // Security review follow-up ("organic GitHub signups after the backfill
            // have no Account-linking hook"): GitHub OAuth is itself the proof of
            // email ownership, so every User row is verified by construction — link it
            // to its deterministic Account the first time we see it with no link yet,
            // on signup AND on every subsequent login, rather than only during a batch
            // backfill run. Same collision guard as the OTP verify hook: never merges
            // into an Account a different credential row already holds.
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
