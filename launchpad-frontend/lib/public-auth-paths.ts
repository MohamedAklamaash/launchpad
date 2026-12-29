const PUBLIC_AUTH_PATH = /\/api\/auth\/(login|signup|methods|forgot-password|verify-reset-otp|reset-password|authenticate-with-otp|refresh)\/?(\?|$)/;

export function isPublicAuthRequest(url: string | undefined): boolean {
  return PUBLIC_AUTH_PATH.test(url ?? '');
}
