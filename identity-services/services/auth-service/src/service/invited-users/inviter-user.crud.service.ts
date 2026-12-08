import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { InvitedUser, UserOTP, RefreshToken, Membership } from '@/db';
import type { Transaction } from 'sequelize';
import { sequelize } from '@/db/sequalize';
import { hashPassword } from '@/utils/handle-password';
import { HttpError } from '@launchpad/common';
import { InvitedUserRegisterInput } from '@/types/auth.invited_user.types';
import { authorizeMemberRemoval, clampInvitedRole, primaryRole } from '@/utils/role';
import {
    PublishUserRegistered,
    userAuthenticationQueue,
} from '@/messaging/producer/user-created.message';
import { AUTHENTICATE_INVITED_USER_EVENT } from '@launchpad/common';
import { OTP_PURPOSE } from '@/types/otp-purpose';
import { otpAttempts } from '@/utils/otp-attempts';
import { env } from '@/config/env';

export class InvitedUserService extends BaseService {
    public async listInvitedBy(inviterId: string) {
        return InvitedUser.findAll({
            where: { invited_by: inviterId },
            order: [['created_at', 'DESC']],
        });
    }

    // Remove a member from one or more orgs (infras). The caller may only act on infras they
    // own; an empty request means "every org I own that this member belongs to". The account is
    // deleted only when this leaves them in no orgs — otherwise they keep their other orgs.
    public async removeFromOrg(
        callerOwnedInfras: string[],
        targetUserId: string,
        infraIds: string[],
    ) {
        return sequelize.transaction(async (transaction) => {
            const target = await InvitedUser.findByPk(targetUserId, {
                transaction,
                lock: transaction.LOCK.UPDATE,
            });
            if (!target) throw new HttpError(404, 'Member not found');

            const nextRoles = { ...(target.roles ?? {}) };
            const { toRemove, error } = authorizeMemberRemoval(
                callerOwnedInfras,
                nextRoles,
                infraIds,
            );
            if (error) throw new HttpError(error.status, error.message);

            for (const infra of toRemove) delete nextRoles[infra];
            const remaining = Object.keys(nextRoles);

            if (remaining.length === 0) {
                await this.assertNoActiveMemberships(target.account_id, transaction);
                await UserOTP.destroy({ where: { invited_user_id: target.id }, transaction });
                await RefreshToken.destroy({ where: { user_id: target.id }, transaction });
                await target.destroy({ transaction });
                return { removed: true, deleted_account: true };
            }

            target.roles = nextRoles;
            target.infra_id = remaining;
            target.role = primaryRole(nextRoles);
            await target.save({ transaction });
            return { removed: true, deleted_account: false };
        });
    }

    private async assertNoActiveMemberships(accountId: string | null, transaction: Transaction) {
        if (!accountId) return;
        const active = await Membership.count({
            where: { account_id: accountId, removed_at: null },
            transaction,
        });
        if (active > 0) {
            throw new HttpError(
                409,
                'Member still belongs to an organization - remove them from the organization instead',
            );
        }
    }

    private async enforceInviteLimit(email: string): Promise<void> {
        let allowed: boolean;
        try {
            allowed = await otpAttempts.consumeInviteSlot(email);
        } catch (error) {
            console.error('invite rate limit check failed, refusing invite', error);
            throw new HttpError(503, 'Invites are temporarily unavailable - try again shortly');
        }
        if (!allowed) throw new HttpError(429, 'Too many invites for this email - try again later');
    }

    public async register(input: InvitedUserRegisterInput, super_user: string) {
        const { email, password, user_name, infra_id, role } = input;
        const invitedRole = clampInvitedRole(role);
        await this.enforceInviteLimit(email);
        const committed = await sequelize.transaction(async (transaction) => {
            const existingUser = await InvitedUser.findOne({ where: { email }, transaction });
            const existingUserName = await InvitedUser.findOne({
                where: { user_name },
                transaction,
            });
            if (existingUserName && !existingUser) {
                throw new HttpError(409, 'Username already taken');
            }
            let user: InvitedUser;
            const preExisting = existingUser !== null;
            let requiresVerification = true;

            if (existingUser) {
                if (env.ORGS_ENABLED && existingUser.account_id) {
                    throw new HttpError(409, 'User already registered');
                }
                const nextRoles = { ...(existingUser.roles ?? {}) };
                const isNewInfra = !(infra_id in nextRoles);

                if (
                    !isNewInfra &&
                    existingUser.is_authenticated &&
                    nextRoles[infra_id] === invitedRole
                ) {
                    throw new HttpError(
                        409,
                        'User already registered and authenticated in this infra',
                    );
                }

                nextRoles[infra_id] = invitedRole;
                existingUser.roles = nextRoles;
                existingUser.infra_id = Object.keys(nextRoles);
                existingUser.role = primaryRole(nextRoles);
                if (isNewInfra) existingUser.is_authenticated = false;
                requiresVerification = isNewInfra || !existingUser.is_authenticated;
                user = await existingUser.save({ transaction });
            } else {
                const passwordHash = await hashPassword(password);
                user = await InvitedUser.create(
                    {
                        email,
                        user_name: user_name,
                        infra_id: [infra_id],
                        roles: { [infra_id]: invitedRole },
                        password_hash: passwordHash,
                        role: invitedRole,
                        is_authenticated: false,
                        invited_by: super_user,
                    },
                    { transaction },
                );
            }

            let otp: string | undefined;
            if (requiresVerification) {
                const otpRecord = await this.createOTP(
                    user.id,
                    infra_id,
                    OTP_PURPOSE.REGISTER,
                    transaction,
                );
                otp = otpRecord.otp;
            }

            return { user, otp, preExisting };
        });

        // Emit side effects only after the transaction commits — a rollback must not
        // enqueue an OTP email or publish a user/roles event for state that never persisted.
        const { user, otp, preExisting } = committed;
        if (otp) {
            // The job payload carries the OTP in plaintext — BullMQ keeps completed/failed
            // jobs in Redis by default, which would leave a guessable-if-short-lived
            // secret sitting there indefinitely. Drop it as soon as the consumer succeeds;
            // cap how long a failed job (and its payload) lingers if it doesn't.
            await userAuthenticationQueue.add(
                AUTHENTICATE_INVITED_USER_EVENT,
                {
                    user_id: user.id,
                    email,
                    otp,
                    infra_id,
                    source: 'mail',
                    user_name,
                },
                { removeOnComplete: true, removeOnFail: { age: 3600 } },
            );
        }

        try {
            PublishUserRegistered({
                id: user.id,
                email,
                user_name,
                created_at: user.created_at,
                infra_id: user.infra_id,
                role: user.role,
                roles: user.roles,
                updated_at: user.updated_at,
                metadata: {},
                invited_by: super_user,
            });
        } catch (pubError) {
            console.error('Failed to publish user registered event', pubError);
        }

        return { user, otp, preExisting };
    }
}
