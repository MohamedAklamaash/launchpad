import Redis from 'ioredis';
import { QueryTypes, type Transaction } from 'sequelize';
import { redisConfig } from '@/client/redis';
import { sequelize } from '@/db/sequalize';
import { normalizeEmail } from '@/utils/account-id';

const redis = new Redis(redisConfig);

const INCR_WITH_WINDOW_SCRIPT = `
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return count
`;

const incrementWithWindow = async (key: string, windowSeconds: number): Promise<number> =>
    Number(await redis.eval(INCR_WITH_WINDOW_SCRIPT, 1, key, String(windowSeconds)));

export const MAX_OTP_ATTEMPTS = 5;
export const MAX_INVITES_PER_WINDOW = 3;
export const MAX_ORG_INVITES_PER_WINDOW = 20;
export const MAX_ORG_EMAIL_INVITES_PER_WINDOW = 3;
export const MAX_GLOBAL_EMAIL_INVITES_PER_WINDOW = 10;
export const MAX_ORG_CREATES_PER_WINDOW = 5;
export const MAX_ORG_ACTIONS_PER_WINDOW = 60;
export const MAX_AUDIT_READS_PER_WINDOW = 60;
export const MAX_SIGNUPS_PER_EMAIL_PER_WINDOW = 3;
export const MAX_SIGNUPS_PER_IP_PER_WINDOW = 20;
export const MAX_LOGIN_FAILURES_PER_WINDOW = 10;
export const LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60;
const AUDIT_READ_WINDOW_SECONDS = 60;
const INVITE_WINDOW_SECONDS = 60 * 60;
const ATTEMPT_WINDOW_MINUTES = 10;

export const NIL_INVITED_USER_ID = '00000000-0000-0000-0000-000000000000';

interface ClaimRow {
    id: string;
    email: string;
    user_name: string;
    role: string;
    roles: Record<string, string>;
    infra_id: string[];
    created_at: Date;
    failed_otp_attempts: number;
    account_id: string | null;
    signup_method: string | null;
}

export interface OTPAttemptClaim {
    userId: string;
    email: string;
    user_name: string;
    role: string;
    roles: Record<string, string>;
    infra_id: string[];
    created_at: Date;
    attempts: number;
    accountId: string | null;
    signupMethod: string | null;
}

export const otpAttempts = {
    async claimAttempt(email: string): Promise<OTPAttemptClaim | null> {
        const rows = await sequelize.query<ClaimRow>(
            `UPDATE invited_users SET
                failed_otp_attempts = CASE
                    WHEN otp_attempts_window_start IS NULL
                      OR otp_attempts_window_start < NOW() - INTERVAL '${ATTEMPT_WINDOW_MINUTES} minutes'
                    THEN 1
                    ELSE failed_otp_attempts + 1
                END,
                otp_attempts_window_start = CASE
                    WHEN otp_attempts_window_start IS NULL
                      OR otp_attempts_window_start < NOW() - INTERVAL '${ATTEMPT_WINDOW_MINUTES} minutes'
                    THEN NOW()
                    ELSE otp_attempts_window_start
                END
             WHERE lower(email) = :email
             RETURNING id, email, user_name, role, roles, infra_id, created_at,
                       failed_otp_attempts, account_id, signup_method`,
            { replacements: { email: normalizeEmail(email) }, type: QueryTypes.SELECT },
        );
        const row = rows[0];
        if (!row) return null;
        return {
            userId: row.id,
            email: row.email,
            user_name: row.user_name,
            role: row.role,
            roles: row.roles,
            infra_id: row.infra_id,
            created_at: row.created_at,
            attempts: row.failed_otp_attempts,
            accountId: row.account_id,
            signupMethod: row.signup_method,
        };
    },

    async resetAttempts(userId: string, transaction?: Transaction): Promise<void> {
        await sequelize.query(
            'UPDATE invited_users SET failed_otp_attempts = 0, otp_attempts_window_start = NULL WHERE id = :userId',
            { replacements: { userId }, type: QueryTypes.UPDATE, transaction },
        );
    },

    async shouldThrottleForgotPassword(email: string): Promise<boolean> {
        const normalized = email.toLowerCase();
        const [perMinute, perHour] = await Promise.all([
            incrementWithWindow(`forgot-password-throttle:1m:${normalized}`, 60),
            incrementWithWindow(`forgot-password-throttle:1h:${normalized}`, 60 * 60),
        ]);
        return perMinute > 1 || perHour > 5;
    },

    async consumeSignupSlot(email: string, ip: string): Promise<boolean> {
        const [perEmail, perIp] = await Promise.all([
            incrementWithWindow(
                `signup-throttle:email:${normalizeEmail(email)}`,
                INVITE_WINDOW_SECONDS,
            ),
            incrementWithWindow(`signup-throttle:ip:${ip}`, INVITE_WINDOW_SECONDS),
        ]);
        return (
            perEmail <= MAX_SIGNUPS_PER_EMAIL_PER_WINDOW && perIp <= MAX_SIGNUPS_PER_IP_PER_WINDOW
        );
    },

    async consumeInviteSlot(email: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `invite-throttle:legacy:${normalizeEmail(email)}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_INVITES_PER_WINDOW;
    },

    async consumeOrgInviteSlot(organizationId: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `budget:invites:org:${organizationId}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_ORG_INVITES_PER_WINDOW;
    },

    async consumeOrgEmailInviteSlot(organizationId: string, email: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `invite-throttle:org:${organizationId}:${normalizeEmail(email)}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_ORG_EMAIL_INVITES_PER_WINDOW;
    },

    async consumeOrgCreateSlot(accountId: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `budget:org-create:account:${accountId}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_ORG_CREATES_PER_WINDOW;
    },

    async consumeOrgActionSlot(organizationId: string, actorAccountId: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `budget:org-action:${organizationId}:${actorAccountId}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_ORG_ACTIONS_PER_WINDOW;
    },

    async consumeAuditReadSlot(organizationId: string, actorAccountId: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `budget:audit-read:${organizationId}:${actorAccountId}`,
            AUDIT_READ_WINDOW_SECONDS,
        );
        return count <= MAX_AUDIT_READS_PER_WINDOW;
    },

    async consumeGlobalEmailInviteSlot(email: string): Promise<boolean> {
        const count = await incrementWithWindow(
            `invite-throttle:global:${normalizeEmail(email)}`,
            INVITE_WINDOW_SECONDS,
        );
        return count <= MAX_GLOBAL_EMAIL_INVITES_PER_WINDOW;
    },
};

const loginFailureKey = (email: string) => `login-failures:${normalizeEmail(email)}`;

export const loginFailures = {
    async blockedForSeconds(email: string): Promise<number> {
        const key = loginFailureKey(email);
        const [count, ttl] = await Promise.all([redis.get(key), redis.ttl(key)]);
        if (Number(count ?? 0) < MAX_LOGIN_FAILURES_PER_WINDOW) return 0;
        return ttl > 0 ? ttl : LOGIN_FAILURE_WINDOW_SECONDS;
    },

    async record(email: string): Promise<void> {
        await incrementWithWindow(loginFailureKey(email), LOGIN_FAILURE_WINDOW_SECONDS);
    },

    async clear(email: string): Promise<void> {
        await redis.del(loginFailureKey(email));
    },
};
