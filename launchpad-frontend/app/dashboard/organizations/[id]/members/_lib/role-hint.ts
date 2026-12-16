import type { AssignableRole } from '@/types/organization';

export const ROLE_HINT: Record<AssignableRole, string> = {
  admin: 'Everything a developer can, plus connect cloud accounts, databases, domains, costs and members',
  developer: 'Deploy, roll back, edit environment variables, read build and app logs',
  viewer: 'Read-only: sees infrastructures, apps, status and deploy results',
};
