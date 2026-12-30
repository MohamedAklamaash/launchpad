import { sequelize } from '@/db/sequalize';
import { USER_ROLE } from '@/types/auth.invited_user.types';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';

export interface InvitedUserAttributes {
    id: string;
    infra_id: string[];
    invited_by: string;
    email: string;
    user_name: string;
    password_hash: string;
    role: USER_ROLE;
    roles: Record<string, USER_ROLE>;
    forgot_password: boolean;
    is_authenticated: boolean;
    opt_id: string;
    created_at: Date;
    updated_at: Date;
    failed_otp_attempts: number;
    otp_attempts_window_start: Date | null;
    account_id: string | null;
    email_verified_at: Date | null;
    password_reset_required_at: Date | null;
    signup_method: string | null;
    metadata: Record<string, unknown> | null;
}

export type InvitedUserCreationAttributes = Optional<
    InvitedUserAttributes,
    | 'id'
    | 'created_at'
    | 'updated_at'
    | 'forgot_password'
    | 'is_authenticated'
    | 'opt_id'
    | 'roles'
    | 'failed_otp_attempts'
    | 'otp_attempts_window_start'
    | 'account_id'
    | 'email_verified_at'
    | 'password_reset_required_at'
    | 'signup_method'
    | 'metadata'
>;

export class InvitedUser extends Model<InvitedUserAttributes, InvitedUserCreationAttributes> {
    declare id: string;
    declare infra_id: string[];
    declare invited_by: string;
    declare email: string;
    declare user_name: string;
    declare password_hash: string;
    declare role: USER_ROLE;
    declare roles: Record<string, USER_ROLE>;
    declare forgot_password: boolean;
    declare is_authenticated: boolean;
    declare opt_id: string;
    declare created_at: Date;
    declare updated_at: Date;
    declare failed_otp_attempts: number;
    declare otp_attempts_window_start: Date | null;
    declare account_id: string | null;
    declare email_verified_at: Date | null;
    declare password_reset_required_at: Date | null;
    declare signup_method: string | null;
    declare metadata: Record<string, unknown> | null;
}

InvitedUser.init(
    {
        id: {
            type: DataTypes.UUID,
            defaultValue: () => uuidv7(),
            primaryKey: true,
        },
        infra_id: {
            type: DataTypes.ARRAY(DataTypes.UUID),
            allowNull: false,
        },
        invited_by: {
            type: DataTypes.UUID,
            allowNull: false,
        },
        email: {
            type: DataTypes.STRING,
            allowNull: false,
            unique: true,
        },
        user_name: {
            type: DataTypes.STRING,
            allowNull: false,
        },
        password_hash: {
            type: DataTypes.STRING,
            allowNull: false,
        },
        role: {
            type: DataTypes.ENUM(...Object.values(USER_ROLE)),
            allowNull: false,
        },
        roles: {
            type: DataTypes.JSONB,
            allowNull: false,
            defaultValue: {},
        },
        forgot_password: {
            type: DataTypes.BOOLEAN,
            allowNull: false,
            defaultValue: false,
        },
        is_authenticated: {
            type: DataTypes.BOOLEAN,
            allowNull: false,
            defaultValue: false,
        },
        opt_id: {
            type: DataTypes.UUID,
            allowNull: true,
        },
        created_at: {
            type: DataTypes.DATE,
            allowNull: false,
            defaultValue: DataTypes.NOW,
        },
        updated_at: {
            type: DataTypes.DATE,
            allowNull: false,
            defaultValue: DataTypes.NOW,
        },
        failed_otp_attempts: {
            type: DataTypes.INTEGER,
            allowNull: false,
            defaultValue: 0,
        },
        otp_attempts_window_start: {
            type: DataTypes.DATE,
            allowNull: true,
        },
        account_id: {
            type: DataTypes.UUID,
            allowNull: true,
        },
        email_verified_at: {
            type: DataTypes.DATE,
            allowNull: true,
        },
        password_reset_required_at: {
            type: DataTypes.DATE,
            allowNull: true,
        },
        signup_method: {
            type: DataTypes.STRING,
            allowNull: true,
        },
        metadata: {
            type: DataTypes.JSON,
            allowNull: true,
        },
    },
    {
        sequelize,
        tableName: 'invited_users',
        indexes: [],
    },
);
