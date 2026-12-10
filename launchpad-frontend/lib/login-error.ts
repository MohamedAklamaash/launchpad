// `/login?error=` is reachable by anyone with a link, so its text is never shown verbatim:
// a known code or server message maps to fixed copy, anything else to a generic line.
// The value comes from useSearchParams, which has already percent-decoded it.
const KNOWN_ERRORS: Record<string, string> = {
  access_denied: 'GitHub sign-in was cancelled.',
  'Missing tokens': 'Sign-in did not finish. Try again.',
  'Authentication failed': 'Sign-in did not finish. Try again.',
  'Invalid token': 'GitHub sign-in failed. Try again.',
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

// Credentials login answers 404 "User not found" and 401 "Invalid password" differently;
// the form shows one message for both so it does not confirm which emails have accounts.
const WRONG_CREDENTIALS = new Set(['user not found', 'invalid password']);

export function credentialsErrorMessage(serverMessage: string): string {
  if (!serverMessage || WRONG_CREDENTIALS.has(serverMessage.trim().toLowerCase())) {
    return 'Wrong email or password.';
  }
  return serverMessage;
}
