import { v5 as uuidv5 } from 'uuid';

export const ORG_NAMESPACE = '4c900569-d11e-46e2-b34c-cd677a57ca73';

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const canonicalizeUuid = (value: string): string => {
    const normalized = value.trim().toLowerCase();
    if (!UUID_PATTERN.test(normalized)) {
        throw new Error(`canonicalizeUuid: not a well-formed UUID: ${value}`);
    }
    return normalized;
};

export const personalOrgId = (legacyUserId: string): string =>
    uuidv5(canonicalizeUuid(legacyUserId), ORG_NAMESPACE);
