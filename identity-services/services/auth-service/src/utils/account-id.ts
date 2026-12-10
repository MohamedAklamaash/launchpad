import { v5 as uuidv5 } from 'uuid';

export const ACCOUNT_NAMESPACE = 'fedc231c-616e-4c0c-a2a8-bfb9491b9bd1';

export const normalizeEmail = (email: string): string => email.trim().toLowerCase();

export const accountIdForEmail = (email: string): string =>
    uuidv5(normalizeEmail(email), ACCOUNT_NAMESPACE);
