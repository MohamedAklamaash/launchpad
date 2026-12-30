import { apiClient, revokeCurrentUserSessions } from './client';
import { AuthResponse, InvitedUser, User } from '@/types/auth';

import { normalizeSignInMethods, type SignInMethods } from '@/lib/sign-in-methods';

export type { SignInMethods };

const API_GATEWAY = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export const authApi = {
  githubLogin: () => {
    window.location.href = `${API_GATEWAY}/api/user/login`;
  },

  googleLogin: () => {
    window.location.href = `${API_GATEWAY}/api/user/google/login`;
  },

  oauthLogin: (loginPath: string) => {
    window.location.href = `${API_GATEWAY}${loginPath}`;
  },

  methods: async (): Promise<SignInMethods> => {
    const { data } = await apiClient.get('/api/auth/methods');
    return normalizeSignInMethods(data);
  },

  signup: async (email: string, userName: string): Promise<void> => {
    await apiClient.post('/api/auth/signup', { email, user_name: userName });
  },

  getCurrentUser: async (): Promise<User> => {
    const { data } = await apiClient.get('/api/user/me');
    return data;
  },

  logout: async (): Promise<void> => {
    await revokeCurrentUserSessions();
    localStorage.removeItem('access_token');
    localStorage.removeItem('refresh_token');
  },

  credentialsLogin: async (email: string, password: string): Promise<AuthResponse> => {
    const { data } = await apiClient.post('/api/auth/login', { email, password });
    return data;
  },

  verifyOtp: async (email: string, otp: string, newPassword?: string): Promise<AuthResponse> => {
    const { data } = await apiClient.post('/api/auth/authenticate-with-otp', {
      email,
      otp,
      ...(newPassword ? { new_password: newPassword } : {}),
    });
    return data;
  },

  forgotPassword: async (email: string): Promise<void> => {
    await apiClient.post('/api/auth/forgot-password', { email });
  },

  verifyResetOtp: async (email: string, otp: string): Promise<{ token: string }> => {
    const { data } = await apiClient.post('/api/auth/verify-reset-otp', { email, otp });
    return data;
  },

  resetPassword: async (token: string, newPassword: string): Promise<void> => {
    await apiClient.post('/api/auth/reset-password', { token, newPassword });
  },

  updatePassword: async (oldPassword: string, newPassword: string): Promise<void> => {
    const { data } = await apiClient.post('/api/auth/update-password', { oldPassword, newPassword });
    if (data?.access_token && data?.refresh_token) {
      localStorage.setItem('access_token', data.access_token);
      localStorage.setItem('refresh_token', data.refresh_token);
    }
  },

  inviteUser: async (payload: {
    email: string;
    password: string;
    user_name: string;
    infra_id: string;
    role: 'admin' | 'user' | 'guest';
  }): Promise<{ message: string; user_id: string; otp?: string }> => {
    const { data } = await apiClient.post('/api/auth/register', payload);
    return data;
  },

  listInvitedUsers: async (): Promise<InvitedUser[]> => {
    const { data } = await apiClient.get('/api/auth/invited-users');
    return data;
  },

  removeMemberFromOrg: async (userId: string, infraIds: string[]): Promise<{ removed: boolean; deleted_account: boolean }> => {
    const { data } = await apiClient.delete(`/api/auth/invited-users/${userId}`, { data: { infra_ids: infraIds } });
    return data;
  },
};
