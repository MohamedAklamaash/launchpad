import { sequelize } from '@/db/sequalize';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';

export interface ApiTokenAttributes {
    id: string;
    user_id: string;
    organization_id: string | null;
    name: string;
    scope: string;
    token_hash: string;
    token_prefix: string;
    created_at: Date;
    expires_at: Date;
    last_used_at: Date | null;
    last_used_ip: string | null;
    revoked_at: Date | null;
}

export type ApiTokenCreationAttributes = Optional<
    ApiTokenAttributes,
    'id' | 'organization_id' | 'created_at' | 'last_used_at' | 'last_used_ip' | 'revoked_at'
>;

export class ApiToken extends Model<ApiTokenAttributes, ApiTokenCreationAttributes> {
    declare id: string;
    declare user_id: string;
    declare organization_id: string | null;
    declare name: string;
    declare scope: string;
    declare token_hash: string;
    declare token_prefix: string;
    declare created_at: Date;
    declare expires_at: Date;
    declare last_used_at: Date | null;
    declare last_used_ip: string | null;
    declare revoked_at: Date | null;
}

ApiToken.init(
    {
        id: { type: DataTypes.UUID, defaultValue: () => uuidv7(), primaryKey: true },
        user_id: { type: DataTypes.UUID, allowNull: false },
        organization_id: { type: DataTypes.UUID, allowNull: true },
        name: { type: DataTypes.STRING(64), allowNull: false },
        scope: { type: DataTypes.STRING(16), allowNull: false },
        token_hash: { type: DataTypes.STRING(64), allowNull: false, unique: true },
        token_prefix: { type: DataTypes.STRING(16), allowNull: false },
        created_at: { type: DataTypes.DATE, allowNull: false, defaultValue: DataTypes.NOW },
        expires_at: { type: DataTypes.DATE, allowNull: false },
        last_used_at: { type: DataTypes.DATE, allowNull: true },
        last_used_ip: { type: DataTypes.STRING(64), allowNull: true },
        revoked_at: { type: DataTypes.DATE, allowNull: true },
    },
    {
        sequelize,
        tableName: 'api_tokens',
        timestamps: false,
        indexes: [{ fields: ['user_id'] }],
    },
);
