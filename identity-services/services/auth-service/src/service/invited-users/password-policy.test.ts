import { test } from 'node:test';
import assert from 'node:assert/strict';
import { passwordPolicyViolation, PASSWORD_MAX_LENGTH } from '../../utils/password-policy';

const me = { email: 'jane.doe@example.test', name: 'Jane Doe' };

test('accepts a long unique password', () => {
    assert.equal(passwordPolicyViolation('correct-horse-battery-7', me), null);
});

test('rejects short passwords and says how long this one is', () => {
    assert.match(passwordPolicyViolation('short-1', me) ?? '', /at least 10 characters.*has 7/);
});

test('rejects passwords over 72 characters', () => {
    const rule = passwordPolicyViolation('a1'.repeat(PASSWORD_MAX_LENGTH), me);
    assert.match(rule ?? '', /at most 72/);
});

test('rejects common passwords, including case and punctuation variants', () => {
    for (const weak of ['password123', 'Password123', 'QWERTYUIOP', 'pass-word-123']) {
        assert.match(passwordPolicyViolation(weak, me) ?? '', /commonly used/, weak);
    }
});

test('rejects the email address, its local part and the display name', () => {
    assert.match(passwordPolicyViolation('jane.doe@example.test', me) ?? '', /email/);
    assert.match(
        passwordPolicyViolation('janedoe....', { email: 'janedoe@example.test' }) ?? '',
        /email/,
    );
    assert.match(
        passwordPolicyViolation('Jane  Doe  Smith', { name: 'Jane Doe Smith' }) ?? '',
        /name/,
    );
});
