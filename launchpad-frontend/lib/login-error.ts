const KNOWN_ERRORS: Record<string, string> = {
  access_denied: 'Sign-in was cancelled.',
  'Missing tokens': 'Sign-in did not finish. Try again.',
  'Authentication failed': 'Sign-in did not finish. Try again.',
  'Invalid token': 'GitHub sign-in failed. Try again.',
  oauth_state: 'Sign-in took too long or was opened in another browser. Try again.',
  oauth_missing_code: 'Sign-in did not finish. Try again.',
  oauth_failed: 'Sign-in failed. Try again.',
  google_email_unverified:
    'Google reports this email address as not verified. Verify it with Google, or sign in another way.',
  google_unavailable:
    'Google sign-in is not set up on this Launchpad. Ask your administrator, or sign in another way.',
  oauth_unavailable:
    'That sign-in method is not set up on this Launchpad. Sign in another way, or ask your administrator.',
  oauth_email_unverified:
    'That provider reports your email address as not confirmed. Confirm it there, or sign in another way.',
  account_conflict:
    'This email is already linked to a different sign-in account, such as another GitHub or Google account. Contact support.',
  account_exists:
    'This email already has a Launchpad account that signs in with email and password. Sign in that way, or with Google, then connect GitHub in Settings.',
};

const ACCOUNT_CONFLICT = /already linked to a different GitHub account/i;

export const GENERIC_LOGIN_ERROR = 'Sign-in failed. Try again.';

export function loginErrorMessage(raw: string | null): string | null {
  if (!raw) return null;
  if (Object.hasOwn(KNOWN_ERRORS, raw)) return KNOWN_ERRORS[raw];
  if (ACCOUNT_CONFLICT.test(raw)) {
    return KNOWN_ERRORS.account_conflict;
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
