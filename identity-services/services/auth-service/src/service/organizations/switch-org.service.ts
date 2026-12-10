import { Transaction } from 'sequelize';
import { HttpError } from '@launchpad/common';
import { InvitedUser, Membership, RefreshToken, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { verifyRefreshToken } from '@/utils/handle-token';
import { canonicalizeUuid } from '@/utils/org-id';
import { assertOrgsEnabled } from './org-guard';
import { BaseService } from '@/service/invited-users/invited-user.base.service';

export interface CredentialRow {
    table: 'users' | 'invited_users';
    id: string;
    email: string;
    user_name: string;
    role: string;
    roles?: Record<string, string>;
    infra_id: string[];
    created_at: Date;
    profile_url?: string;
    account_id: string | null;
    email_verified_at?: Date | null;
}

export const findCredentialRow = async (
    userId: string,
    transaction?: Transaction,
): Promise<CredentialRow | null> => {
    const user = await User.findByPk(userId, { transaction });
    if (user) {
        return {
            table: 'users',
            id: user.id,
            email: user.email,
            user_name: user.user_name,
            role: user.role,
            infra_id: user.infra_id || [],
            created_at: user.created_at,
            profile_url: user.profile_url,
            account_id: user.account_id,
        };
    }

    const invitedUser = await InvitedUser.findByPk(userId, { transaction });
    if (invitedUser) {
        return {
            table: 'invited_users',
            id: invitedUser.id,
            email: invitedUser.email,
            user_name: invitedUser.user_name,
            role: invitedUser.role,
            roles: invitedUser.roles,
            infra_id: invitedUser.infra_id || [],
            created_at: invitedUser.created_at,
            account_id: invitedUser.account_id,
            email_verified_at: invitedUser.email_verified_at,
        };
    }

    return null;
};

export interface SwitchOrgInput {
    callerId: string;
    refreshToken: string;
    organizationId: string;
}

export class SwitchOrgService extends BaseService {
    public async switchOrg(input: SwitchOrgInput) {
        assertOrgsEnabled();

        let organizationId: string;
        try {
            organizationId = canonicalizeUuid(input.organizationId);
        } catch {
            throw new HttpError(400, 'organization_id must be a well-formed UUID');
        }

        const payload = verifyRefreshToken(input.refreshToken);
        if (payload.sub !== input.callerId) {
            throw new HttpError(401, 'Invalid refresh token');
        }

        return sequelize.transaction(async (transaction) => {
            const tokenRecord = await RefreshToken.findOne({
                where: { token_id: payload.tokenId, user_id: payload.sub },
                transaction,
                lock: transaction.LOCK.UPDATE,
            });
            if (!tokenRecord) throw new HttpError(401, 'Invalid refresh token');

            const user = await findCredentialRow(payload.sub, transaction);
            if (!user) throw new HttpError(404, 'User not found');

            const accountId = user.email_verified_at !== null ? user.account_id : null;

            const membership = accountId
                ? await Membership.findOne({
                      where: {
                          organization_id: organizationId,
                          account_id: accountId,
                          removed_at: null,
                      },
                      transaction,
                  })
                : null;
            if (!membership) {
                throw new HttpError(404, 'Organization not found');
            }

            await tokenRecord.destroy({ transaction });
            const newTokenRecord = await this.createRefreshToken(
                user.id,
                transaction,
                organizationId,
            );

            return this.buildAuthResponse(user, newTokenRecord.token_id, payload.auth_time, {
                accountId,
                orgId: organizationId,
            });
        });
    }
}
