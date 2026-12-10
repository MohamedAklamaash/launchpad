import { sanitizeDisplayName } from '@launchpad/common';
import { ORG_ROLE, type OrgRole } from '@/types/org-role';

const ANONYMOUS_NAME = 'Member';

export const canSeeEmails = (role: OrgRole): boolean => role !== ORG_ROLE.VIEWER;

export const displayNameFor = (raw: string | null | undefined, viewerRole: OrgRole): string => {
    if (viewerRole === ORG_ROLE.VIEWER && raw?.includes('@')) return ANONYMOUS_NAME;
    return sanitizeDisplayName(raw ?? '') || ANONYMOUS_NAME;
};
