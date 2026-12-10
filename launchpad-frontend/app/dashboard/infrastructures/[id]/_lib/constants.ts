import { ApplicationStatus } from '@/types/application';

export const API_GATEWAY_URL = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export const APP_IN_FLIGHT_STATUSES: ApplicationStatus[] = ['CREATED', 'BUILDING', 'PUSHING_IMAGE', 'DEPLOYING'];

export const ROLE_COLORS: Record<string, string> = {
  super_admin: 'text-brand',
  admin: 'text-foreground',
  user: 'text-success',
  guest: 'text-muted-foreground',
};
