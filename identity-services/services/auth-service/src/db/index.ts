import { sequelize } from '@/db/sequalize';

import { UserOTP } from './models/invited-user-otp.model';
import { PasswordSettings } from './models/password-settings.model';
import { RefreshToken } from './models/refresh-token.model';
import { InvitedUser } from './models/invited-user.model';
import { User } from './models/user.model';
import { Account } from './models/account.model';
import { AuthIdentity } from './models/auth-identity.model';
import { Organization } from './models/organization.model';
import { Membership } from './models/membership.model';
import { Invitation } from './models/invitation.model';
import { MembershipAuditEvent } from './models/membership-audit-event.model';
import { OrgEventOutbox } from './models/org-event-outbox.model';
import { ApiToken } from './models/api-token.model';
import { ApiTokenEvent } from './models/api-token-event.model';

export const MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME = 'memberships_one_owner_per_org';
export const MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL =
    "CREATE UNIQUE INDEX IF NOT EXISTS memberships_one_owner_per_org_active ON memberships (organization_id) WHERE role = 'owner' AND removed_at IS NULL";

export const ORG_EVENT_OUTBOX_PENDING_INDEX_SQL =
    'CREATE INDEX IF NOT EXISTS org_event_outbox_pending ON org_event_outbox (seq) WHERE sent_at IS NULL';

const applyPendingSchemaPatches = async () => {
    await sequelize.query(
        "ALTER TABLE invited_user_otp ADD COLUMN IF NOT EXISTS purpose VARCHAR(255) NOT NULL DEFAULT 'register'",
    );
    await sequelize.query(
        'ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS failed_otp_attempts INTEGER NOT NULL DEFAULT 0',
    );
    await sequelize.query(
        'ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS otp_attempts_window_start TIMESTAMPTZ',
    );
    await sequelize.query('ALTER TABLE users ADD COLUMN IF NOT EXISTS account_id UUID');
    await sequelize.query('ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS account_id UUID');
    await sequelize.query(
        'ALTER TABLE memberships ADD COLUMN IF NOT EXISTS removed_at TIMESTAMPTZ',
    );
    await sequelize.query(
        `DROP INDEX IF EXISTS ${MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME}`,
    );
    await sequelize.query(MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL);
    await sequelize.query('ALTER TABLE refresh_tokens ADD COLUMN IF NOT EXISTS active_org_id UUID');
    await sequelize.query(
        'ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ',
    );
    await sequelize.query(
        'ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS password_reset_required_at TIMESTAMPTZ',
    );
    await sequelize.query(
        'ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS signup_method VARCHAR(255)',
    );
    await sequelize.query('ALTER TABLE invited_users ADD COLUMN IF NOT EXISTS metadata JSON');
    await sequelize.query(
        'UPDATE invited_users SET email_verified_at = NOW() WHERE is_authenticated = true AND email_verified_at IS NULL',
    );
    await sequelize.query(ORG_EVENT_OUTBOX_PENDING_INDEX_SQL);
};

export const initModels = async () => {
    await sequelize.sync();
    await applyPendingSchemaPatches();
};

export {
    UserOTP,
    PasswordSettings,
    RefreshToken,
    InvitedUser,
    User,
    Account,
    AuthIdentity,
    Organization,
    Membership,
    Invitation,
    MembershipAuditEvent,
    OrgEventOutbox,
    ApiToken,
    ApiTokenEvent,
};
