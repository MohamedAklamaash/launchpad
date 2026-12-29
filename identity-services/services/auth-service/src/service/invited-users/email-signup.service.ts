import { randomBytes } from 'node:crypto';
import type { Transaction } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';
import {
    HttpError,
    SIGNUP_EXISTING_ACCOUNT_EVENT,
    SIGNUP_VERIFICATION_EVENT,
} from '@launchpad/common';
import { AuthIdentity, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { env } from '@/config/env';
import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { userAuthenticationQueue } from '@/messaging/producer/user-created.message';
import { USER_ROLE } from '@/types/auth.invited_user.types';
import { OTP_PURPOSE } from '@/types/otp-purpose';
import { NO_INFRA_ID, SELF_SIGNUP_METHOD } from '@/types/self-signup';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { hashPassword } from '@/utils/handle-password';
import { emailEquals } from '@/utils/invited-user-email';
import { otpAttempts } from '@/utils/otp-attempts';
import { logger } from '@/utils/logger';

export interface SignupInput {
    email: string;
    user_name: string;
    ip: string;
}

type SignupOutcome =
    | { kind: 'code'; userId: string; otp: string }
    | { kind: 'existing'; userName: string; methods: string[] };

const unusablePasswordHash = () => hashPassword(randomBytes(32).toString('hex'));

const signupsEnabled = () => env.EMAIL_SIGNUP_ENABLED && env.ORGS_ENABLED;

const consumeSignupSlot = async (email: string, ip: string): Promise<boolean> => {
    try {
        return await otpAttempts.consumeSignupSlot(email, ip);
    } catch (error) {
        logger.error({ error }, 'sign-up rate limit check failed, refusing sign-up');
        throw new HttpError(503, 'Sign-up is temporarily unavailable - try again shortly');
    }
};

export class EmailSignupService extends BaseService {
    public async requestSignup(input: SignupInput): Promise<void> {
        if (!signupsEnabled()) throw new HttpError(404, 'Sign-up with email is not turned on');

        const email = normalizeEmail(input.email);
        const placeholderHash = await unusablePasswordHash();
        if (!(await consumeSignupSlot(email, input.ip))) return;

        const outcome = await sequelize.transaction((transaction) =>
            this.decide(email, input.user_name, placeholderHash, transaction),
        );
        await this.notify(email, input.user_name, outcome);
    }

    private async decide(
        email: string,
        userName: string,
        placeholderHash: string,
        transaction: Transaction,
    ): Promise<SignupOutcome> {
        await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
            replacements: { key: `account-link:${accountIdForEmail(email)}` },
            transaction,
        });
        const [credentialUser, invited] = await Promise.all([
            User.findOne({ where: emailEquals(email), transaction }),
            InvitedUser.findOne({ where: emailEquals(email), transaction }),
        ]);
        if (credentialUser || (invited && !this.isPendingSelfSignup(invited))) {
            return {
                kind: 'existing',
                userName: credentialUser?.user_name ?? invited?.user_name ?? userName,
                methods: await this.signInMethods(credentialUser, invited, transaction),
            };
        }
        const row = invited
            ? await this.restartPendingSignup(invited, userName, placeholderHash, transaction)
            : await this.createPendingSignup(email, userName, placeholderHash, transaction);
        const otp = await this.createOTP(row.id, NO_INFRA_ID, OTP_PURPOSE.REGISTER, transaction);
        return { kind: 'code', userId: row.id, otp: otp.otp };
    }

    private isPendingSelfSignup(row: InvitedUser): boolean {
        return row.signup_method === SELF_SIGNUP_METHOD && row.email_verified_at === null;
    }

    private async signInMethods(
        credentialUser: User | null,
        invited: InvitedUser | null,
        transaction: Transaction,
    ): Promise<string[]> {
        const methods: string[] = [];
        const github = (credentialUser?.metadata as { github?: unknown } | null)?.github;
        if (github) methods.push('GitHub');
        const holderId = credentialUser?.id ?? invited?.id;
        const google = holderId
            ? await AuthIdentity.findOne({
                  where: { provider: 'google', credential_id: holderId },
                  transaction,
              })
            : null;
        if (google) methods.push('Google');
        if (invited?.email_verified_at) methods.push('email and password');
        return methods;
    }

    private restartPendingSignup(
        row: InvitedUser,
        userName: string,
        placeholderHash: string,
        transaction: Transaction,
    ) {
        row.user_name = userName;
        row.password_hash = placeholderHash;
        return row.save({ transaction });
    }

    private createPendingSignup(
        email: string,
        userName: string,
        placeholderHash: string,
        transaction: Transaction,
    ) {
        const id = uuidv7();
        return InvitedUser.create(
            {
                id,
                email,
                user_name: userName,
                infra_id: [],
                roles: {},
                role: USER_ROLE.SUPER_ADMIN,
                password_hash: placeholderHash,
                is_authenticated: false,
                invited_by: id,
                signup_method: SELF_SIGNUP_METHOD,
            },
            { transaction },
        );
    }

    private async notify(email: string, userName: string, outcome: SignupOutcome): Promise<void> {
        const options = { removeOnComplete: true, removeOnFail: { age: 3600 } };
        if (outcome.kind === 'code') {
            await userAuthenticationQueue.add(
                SIGNUP_VERIFICATION_EVENT,
                { user_id: outcome.userId, email, otp: outcome.otp, user_name: userName },
                options,
            );
            return;
        }
        await userAuthenticationQueue.add(
            SIGNUP_EXISTING_ACCOUNT_EVENT,
            { email, user_name: outcome.userName, methods: outcome.methods },
            options,
        );
    }
}
