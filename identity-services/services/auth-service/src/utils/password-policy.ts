import { HttpError } from '@launchpad/common';

export const PASSWORD_MIN_LENGTH = 10;
export const PASSWORD_MAX_LENGTH = 72;

const COMMON_PASSWORDS = new Set(
    `password password1 password12 password123 password1234 passw0rd p@ssw0rd p@ssword 1234567890 0123456789
    123456789 12345678 1234567 123456 qwerty qwerty123 qwertyuiop qwerty12345 1qaz2wsx 1q2w3e4r 1q2w3e4r5t
    qazwsxedc zxcvbnm asdfghjkl asdfghjkl1 letmein letmein123 welcome welcome1 welcome123 admin admin123
    administrator administrator1 root toor changeme changeme123 default secret secret123 iloveyou iloveyou1
    monkey monkey123 dragon dragon123 football football1 baseball baseball1 master master123 shadow shadow123
    sunshine sunshine1 princess princess1 superman batman trustno1 abc123 abc12345 abcd1234 abcdefghij
    11111111 111111111 1111111111 0000000000 00000000 1234512345 1234554321 9876543210 987654321
    launchpad launchpad1 launchpad123 launchpad1234 launchpadpassword mypassword mypassword1 mypassword123
    passwordpassword password1! password! password@123 pa55word pa$$word pass1234 pass12345 passpass123
    test1234 test12345 testtest123 testing123 guest guest123 hello123 hello12345 helloworld helloworld1
    freedom whatever whatever1 starwars computer computer1 internet internet1 michael jordan23 liverpool
    charlie123 jennifer123 football123 login login123 access access123 flower123 hunter2 hunter12345 cookie123`
        .split(/\s+/)
        .filter(Boolean),
);

export interface PasswordIdentity {
    email?: string | null;
    name?: string | null;
}

const normalize = (value: string) => value.toLowerCase().replace(/[^a-z0-9]/g, '');

export const passwordPolicyViolation = (
    password: string,
    identity: PasswordIdentity = {},
): string | null => {
    if (password.length < PASSWORD_MIN_LENGTH) {
        return `Use at least ${PASSWORD_MIN_LENGTH} characters. This one has ${password.length}.`;
    }
    if (password.length > PASSWORD_MAX_LENGTH) {
        return `Use at most ${PASSWORD_MAX_LENGTH} characters. This one has ${password.length}.`;
    }
    const lowered = password.toLowerCase();
    if (COMMON_PASSWORDS.has(lowered) || COMMON_PASSWORDS.has(normalize(password))) {
        return 'That password is on the list of the most commonly used passwords. Pick something less guessable.';
    }
    const flat = normalize(password);
    const email = identity.email?.toLowerCase().trim();
    const local = email?.split('@')[0];
    const name = identity.name ? normalize(identity.name) : '';
    if (email && (lowered === email || (local && local.length >= 4 && flat === normalize(local)))) {
        return 'The password cannot be your email address. Pick something different.';
    }
    if (name.length >= 4 && flat === name) {
        return 'The password cannot be your name. Pick something different.';
    }
    return null;
};

export const assertPasswordAllowed = (password: string, identity: PasswordIdentity = {}): void => {
    const violation = passwordPolicyViolation(password, identity);
    if (violation) throw new HttpError(400, violation);
};
