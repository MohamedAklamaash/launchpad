import axios, { AxiosInstance } from 'axios';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { loginUrlWithNext } from '@/lib/post-login';
import { isPublicAuthRequest } from '@/lib/public-auth-paths';
import { isOrgSettling, settlingRetryDelay } from '@/lib/org-settling';

const API_GATEWAY = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export const apiClient: AxiosInstance = axios.create({
  baseURL: API_GATEWAY,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use((config) => {
  if (typeof window !== 'undefined') {
    const token = localStorage.getItem('access_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

async function extractErrorCode(error: unknown): Promise<string | undefined> {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text()) as { code?: string };
      return parsed.code;
    } catch {
      return undefined;
    }
  }
  return (data as { code?: string } | undefined)?.code;
}

const REAUTH_REQUIRED_CODE = 'reauth_required';

function loginRedirectUrl(reason?: 'reauth'): string {
  if (!ORGS_ENABLED) return '/login';
  const base = process.env.NEXT_PUBLIC_BASE_PATH || '';
  const path = window.location.pathname.startsWith(base)
    ? window.location.pathname.slice(base.length) || '/'
    : window.location.pathname;
  const url = loginUrlWithNext(path);
  return reason && url !== '/login' ? `${url}&reason=${reason}` : url;
}

export async function revokeCurrentUserSessions(): Promise<void> {
  try {
    const accessToken = localStorage.getItem('access_token');
    const refreshToken = localStorage.getItem('refresh_token');
    if (!accessToken && !refreshToken) return;
    await axios.post(
      `${API_GATEWAY}/api/auth/revoke`,
      refreshToken ? { refreshToken } : {},
      accessToken ? { headers: { Authorization: `Bearer ${accessToken}` } } : undefined,
    );
  } catch {
  }
}

let refreshInFlight: Promise<string> | null = null;

async function rotateTokens(): Promise<string> {
  const refreshToken = localStorage.getItem('refresh_token');
  if (!refreshToken) throw new Error('No refresh token');
  try {
    const res = await axios.post(`${API_GATEWAY}/api/auth/refresh`, { token: refreshToken });
    const data: { access_token?: string; accessToken?: string; refresh_token?: string; refreshToken?: string } = res.data;
    const newAccess = data.access_token || data.accessToken;
    const newRefresh = data.refresh_token || data.refreshToken;
    if (!newAccess || !newRefresh) throw new Error('Refresh failed');
    localStorage.setItem('access_token', newAccess);
    localStorage.setItem('refresh_token', newRefresh);
    return newAccess;
  } catch (err) {
    const rotatedElsewhere = await tokenRotatedElsewhere(refreshToken);
    if (rotatedElsewhere) return rotatedElsewhere;
    throw err;
  }
}

async function tokenRotatedElsewhere(usedRefreshToken: string): Promise<string | null> {
  for (let attempt = 0; attempt < 10; attempt++) {
    const current = localStorage.getItem('refresh_token');
    const access = localStorage.getItem('access_token');
    if (current && current !== usedRefreshToken && access) return access;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  return null;
}

function refreshAccessToken(): Promise<string> {
  refreshInFlight ??= rotateTokens().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    if (error.response?.status === 401 && (await extractErrorCode(error)) === REAUTH_REQUIRED_CODE) {
      await revokeCurrentUserSessions();
      localStorage.removeItem('access_token');
      localStorage.removeItem('refresh_token');
      localStorage.removeItem('user');
      window.location.href = loginRedirectUrl('reauth');
      return Promise.reject(error);
    }

    if (error.response?.status === 404 && originalRequest?.method === 'get' && isOrgSettling()) {
      const attempt: number = originalRequest._settlingAttempt ?? 0;
      const delay = settlingRetryDelay(attempt);
      if (delay !== null) {
        originalRequest._settlingAttempt = attempt + 1;
        await new Promise((resolve) => setTimeout(resolve, delay));
        return apiClient(originalRequest);
      }
    }

    if (error.response?.status === 401 && !originalRequest._retry && !isPublicAuthRequest(originalRequest?.url)) {
      originalRequest._retry = true;

      try {
        const newAccess = await refreshAccessToken();
        originalRequest.headers.Authorization = `Bearer ${newAccess}`;
        return apiClient(originalRequest);
      } catch (refreshError) {
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        localStorage.removeItem('user');
        window.location.href = loginRedirectUrl();
        return Promise.reject(refreshError);
      }
    }

    return Promise.reject(error);
  }
);
