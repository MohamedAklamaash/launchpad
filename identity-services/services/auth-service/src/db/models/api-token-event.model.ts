import { sequelize } from '@/db/sequalize';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';

export interface ApiTokenEventAttributes {
    id: string;
    token_id: string;
    user_id: string;
    organization_id: string | null;
    action: string;
    scope: string;
    method: string | null;
    path: string | null;
    ip: string | null;
    occurred_at: Date;
}

export type ApiTokenEventCreationAttributes = Optional<
    ApiTokenEventAttributes,
    'id' | 'organization_id' | 'method' | 'path' | 'ip' | 'occurred_at'
>;

export class ApiTokenEvent extends Model<ApiTokenEventAttributes, ApiTokenEventCreationAttributes> {
    declare id: string;
    declare token_id: string;
    declare user_id: string;
    declare organization_id: string | null;
    declare action: string;
    declare scope: string;
    declare method: string | null;
    declare path: string | null;
    declare ip: string | null;
    declare occurred_at: Date;
}

ApiTokenEvent.init(
    {
        id: { type: DataTypes.UUID, defaultValue: () => uuidv7(), primaryKey: true },
        token_id: { type: DataTypes.UUID, allowNull: false },
        user_id: { type: DataTypes.UUID, allowNull: false },
        organization_id: { type: DataTypes.UUID, allowNull: true },
        action: { type: DataTypes.STRING(32), allowNull: false },
        scope: { type: DataTypes.STRING(16), allowNull: false },
        method: { type: DataTypes.STRING(8), allowNull: true },
        path: { type: DataTypes.STRING(256), allowNull: true },
        ip: { type: DataTypes.STRING(64), allowNull: true },
        occurred_at: { type: DataTypes.DATE, allowNull: false, defaultValue: DataTypes.NOW },
    },
    {
        sequelize,
        tableName: 'api_token_events',
        timestamps: false,
        indexes: [
            { fields: ['token_id', 'occurred_at'] },
            { fields: ['organization_id', 'occurred_at'] },
        ],
    },
);
