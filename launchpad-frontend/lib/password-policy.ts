export const PASSWORD_MIN_LENGTH = 10;
export const PASSWORD_MAX_LENGTH = 72;

export interface PasswordCheck {
  id: 'length' | 'identity';
  ok: boolean;
  label: string;
}

const flatten = (value: string) => value.toLowerCase().replace(/[^a-z0-9]/g, '');

export function checkPassword(
  password: string,
  identity: { email?: string; name?: string } = {},
): PasswordCheck[] {
  const flat = flatten(password);
  const email = (identity.email ?? '').toLowerCase().trim();
  const local = flatten(email.split('@')[0] ?? '');
  const name = flatten(identity.name ?? '');
  const sameAsIdentity =
    (email !== '' && password.toLowerCase() === email) ||
    (local.length >= 4 && flat === local) ||
    (name.length >= 4 && flat === name);
  return [
    {
      id: 'length',
      ok: password.length >= PASSWORD_MIN_LENGTH && password.length <= PASSWORD_MAX_LENGTH,
      label: `${PASSWORD_MIN_LENGTH} to ${PASSWORD_MAX_LENGTH} characters`,
    },
    { id: 'identity', ok: !sameAsIdentity, label: 'Not your email address or name' },
  ];
}

export function firstFailedRule(checks: PasswordCheck[], password: string): string | null {
  if (!password) return null;
  const failed = checks.find((c) => !c.ok);
  if (!failed) return null;
  if (failed.id === 'length') {
    return password.length < PASSWORD_MIN_LENGTH
      ? `Use at least ${PASSWORD_MIN_LENGTH} characters. This one has ${password.length}.`
      : `Use at most ${PASSWORD_MAX_LENGTH} characters. This one has ${password.length}.`;
  }
  return 'The password cannot be your email address or name. Pick something different.';
}
