import type { AssignableRole } from '@/types/organization';

export const ROLE_HINT: Record<AssignableRole, string> = {
  admin: 'Manage members and infrastructure',
  developer: 'Deploy, roll back, edit env vars, read logs',
  viewer: 'Read-only: status and deploy results',
};
