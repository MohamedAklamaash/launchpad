import { sequelize } from '@/db/sequalize';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';

export interface AuthIdentityAttributes {
    id: string;
    provider: string;
    subject: string;
    credential_table: 'users' | 'invited_users';
    credential_id: string;
    email: string;
    created_at: Date;
}

export type AuthIdentityCreationAttributes = Optional<AuthIdentityAttributes, 'id' | 'created_at'>;

export class AuthIdentity extends Model<AuthIdentityAttributes, AuthIdentityCreationAttributes> {
    declare id: string;
    declare provider: string;
    declare subject: string;
    declare credential_table: 'users' | 'invited_users';
    declare credential_id: string;
    declare email: string;
    declare created_at: Date;
}

AuthIdentity.init(
    {
        id: { type: DataTypes.UUID, defaultValue: () => uuidv7(), primaryKey: true },
        provider: { type: DataTypes.STRING, allowNull: false },
        subject: { type: DataTypes.STRING, allowNull: false },
        credential_table: { type: DataTypes.STRING, allowNull: false },
        credential_id: { type: DataTypes.UUID, allowNull: false },
        email: { type: DataTypes.STRING, allowNull: false },
        created_at: { type: DataTypes.DATE, allowNull: false, defaultValue: DataTypes.NOW },
    },
    {
        sequelize,
        tableName: 'auth_identities',
        timestamps: false,
        indexes: [
            { unique: true, fields: ['provider', 'subject'] },
            { unique: true, fields: ['provider', 'credential_id'] },
        ],
    },
);
