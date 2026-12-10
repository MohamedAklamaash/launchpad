import { sequelize } from '@/db/sequalize';
import { DataTypes, Model, type Optional } from 'sequelize';
import { v7 as uuidv7 } from 'uuid';

export interface AccountAttributes {
    id: string;
    email: string;
    display_name: string | null;
    created_at: Date;
}

export type AccountCreationAttributes = Optional<
    AccountAttributes,
    'id' | 'created_at' | 'display_name'
>;

export class Account extends Model<AccountAttributes, AccountCreationAttributes> {
    declare id: string;
    declare email: string;
    declare display_name: string | null;
    declare created_at: Date;
}

Account.init(
    {
        id: {
            type: DataTypes.UUID,
            defaultValue: () => uuidv7(),
            primaryKey: true,
        },
        email: {
            type: DataTypes.STRING,
            allowNull: false,
            unique: true,
        },
        display_name: {
            type: DataTypes.STRING,
            allowNull: true,
        },
        created_at: {
            type: DataTypes.DATE,
            allowNull: false,
            defaultValue: DataTypes.NOW,
        },
    },
    {
        sequelize,
        tableName: 'accounts',
        timestamps: false,
    },
);
