import { sequelize } from '@/db/sequalize';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';
import { ORG_ROLE, ORG_ROLE_VALUES, type OrgRole } from '@/types/org-role';

export interface MembershipAttributes {
    id: string;
    organization_id: string;
    account_id: string;
    role: OrgRole;
    version: number;
    removed_at: Date | null;
    created_at: Date;
    updated_at: Date;
}

export type MembershipCreationAttributes = Optional<
    MembershipAttributes,
    'id' | 'version' | 'removed_at' | 'created_at' | 'updated_at'
>;

export class Membership extends Model<MembershipAttributes, MembershipCreationAttributes> {
    declare id: string;
    declare organization_id: string;
    declare account_id: string;
    declare role: OrgRole;
    declare version: number;
    declare removed_at: Date | null;
    declare created_at: Date;
    declare updated_at: Date;
}

Membership.init(
    {
        id: {
            type: DataTypes.UUID,
            defaultValue: () => uuidv7(),
            primaryKey: true,
        },
        organization_id: {
            type: DataTypes.UUID,
            allowNull: false,
        },
        account_id: {
            type: DataTypes.UUID,
            allowNull: false,
        },
        role: {
            type: DataTypes.ENUM(...ORG_ROLE_VALUES),
            allowNull: false,
            defaultValue: ORG_ROLE.VIEWER,
        },
        version: {
            type: DataTypes.INTEGER,
            allowNull: false,
            defaultValue: 1,
        },
        removed_at: {
            type: DataTypes.DATE,
            allowNull: true,
            defaultValue: null,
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
    },
    {
        sequelize,
        tableName: 'memberships',
        timestamps: true,
        createdAt: 'created_at',
        updatedAt: 'updated_at',
        indexes: [
            {
                name: 'memberships_organization_id_account_id_unique',
                unique: true,
                fields: ['organization_id', 'account_id'],
            },
        ],
    },
);
