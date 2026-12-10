export const ORG_ROLE = {
    OWNER: 'owner',
    ADMIN: 'admin',
    DEVELOPER: 'developer',
    VIEWER: 'viewer',
} as const;

export type OrgRole = (typeof ORG_ROLE)[keyof typeof ORG_ROLE];

export const ORG_ROLE_VALUES = Object.values(ORG_ROLE);
