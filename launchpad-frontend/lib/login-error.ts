const KNOWN_ERRORS: Record<string, string> = {
  access_denied: 'GitHub sign-in was cancelled.',
  'Missing tokens': 'Sign-in did not finish. Try again.',
  'Authentication failed': 'Sign-in did not finish. Try again.',
  'Invalid token': 'GitHub sign-in failed. Try again.',
  oauth_state: 'Sign-in took too long or was opened in another browser. Try again.',
  oauth_missing_code: 'Sign-in did not finish. Try again.',
  oauth_failed: 'GitHub sign-in failed. Try again.',
  account_conflict: 'This email is already linked to a different GitHub account. Contact support.',
};

const ACCOUNT_CONFLICT = /already linked to a different GitHub account/i;

export const GENERIC_LOGIN_ERROR = 'Sign-in failed. Try again.';

export function loginErrorMessage(raw: string | null): string | null {
  if (!raw) return null;
  if (Object.hasOwn(KNOWN_ERRORS, raw)) return KNOWN_ERRORS[raw];
  if (ACCOUNT_CONFLICT.test(raw)) {
    return 'This email is already linked to a different GitHub account. Contact support.';
  }
  return GENERIC_LOGIN_ERROR;
}

const WRONG_CREDENTIALS = new Set(['user not found', 'invalid password', 'wrong email or password']);

export function credentialsErrorMessage(serverMessage: string): string {
  if (!serverMessage || WRONG_CREDENTIALS.has(serverMessage.trim().toLowerCase())) {
    return 'Wrong email or password.';
  }
  return serverMessage;
}
