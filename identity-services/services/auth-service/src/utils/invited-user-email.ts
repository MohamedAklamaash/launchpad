import { col, fn, where } from 'sequelize';
import { normalizeEmail } from '@/utils/account-id';

export const emailEquals = (email: string) =>
    where(fn('lower', col('email')), normalizeEmail(email));
