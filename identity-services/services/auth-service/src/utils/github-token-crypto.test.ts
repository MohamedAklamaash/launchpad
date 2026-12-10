import { test } from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import {
    DEV_FALLBACK_KEY,
    GithubTokenCryptoError,
    openGithubToken,
    parseGithubTokenKeys,
    sealGithubMetadata,
    sealGithubToken,
} from '@/utils/github-token-crypto';

const b64 = (k: Buffer) => k.toString('base64');
const newKey = () => b64(randomBytes(32));
const TOKEN = 'gho_example_token_value';

// Same vector as deployment-services/application-service/api/tests/test_github_token_crypto.py:
// both languages must produce and read these exact bytes.
const VECTOR_KEY = b64(Buffer.from([...Array(32).keys()]));
const VECTOR_NONCE = Buffer.from([...Array(12).keys()]);
const VECTOR_SEALED =
    'enc:v1:630dcd29:AAECAwQFBgcICQoLIGq5RLOAoW_iM8j_3oIdA9zntQfETmlLAF7VDs3F6XfHbbyoXGQhwEYFyA';

test('shared cross-language vector seals and opens byte for byte', () => {
    const keys = parseGithubTokenKeys(VECTOR_KEY, 'production');
    assert.equal(sealGithubToken('gho_vector_token_1234567890', keys, VECTOR_NONCE), VECTOR_SEALED);
    assert.deepEqual(openGithubToken(VECTOR_SEALED, keys), {
        token: 'gho_vector_token_1234567890',
        needsReseal: false,
    });
});

test('round trip with a random nonce never repeats ciphertext or exposes the token', () => {
    const keys = parseGithubTokenKeys(newKey(), 'production');
    const a = sealGithubToken(TOKEN, keys);
    const b = sealGithubToken(TOKEN, keys);
    assert.notEqual(a, b);
    assert.ok(a.startsWith(`enc:v1:${keys[0].id}:`));
    assert.ok(!a.includes(TOKEN));
    assert.equal(openGithubToken(a, keys).token, TOKEN);
});

test('any tampering is rejected', () => {
    const keys = parseGithubTokenKeys(newKey(), 'production');
    const sealed = sealGithubToken(TOKEN, keys);
    const payload = sealed.split(':')[3];
    for (let i = 0; i < payload.length; i += 7) {
        const flipped = payload[i] === 'A' ? 'B' : 'A';
        const bad = `${sealed.slice(0, sealed.length - payload.length)}${payload.slice(0, i)}${flipped}${payload.slice(i + 1)}`;
        assert.throws(() => openGithubToken(bad, keys), GithubTokenCryptoError);
    }
    assert.throws(() => openGithubToken(sealed.slice(0, -4), keys), GithubTokenCryptoError);
    assert.throws(() => openGithubToken('enc:v2:abc:def', keys), GithubTokenCryptoError);
    assert.throws(() => openGithubToken('enc:v1:only-one-part', keys), GithubTokenCryptoError);
});

test('a key that did not seal the value cannot open it', () => {
    const sealed = sealGithubToken(TOKEN, parseGithubTokenKeys(newKey(), 'production'));
    assert.throws(
        () => openGithubToken(sealed, parseGithubTokenKeys(newKey(), 'production')),
        GithubTokenCryptoError,
    );
});

test('legacy plaintext is still readable and flagged for resealing', () => {
    const keys = parseGithubTokenKeys(newKey(), 'production');
    assert.deepEqual(openGithubToken(TOKEN, keys), { token: TOKEN, needsReseal: true });
});

test('rotation: an old key still decrypts, and its values are flagged for resealing', () => {
    const oldKey = newKey();
    const sealedUnderOld = sealGithubToken(TOKEN, parseGithubTokenKeys(oldKey, 'production'));
    const rotated = parseGithubTokenKeys(`${newKey()},${oldKey}`, 'production');
    assert.deepEqual(openGithubToken(sealedUnderOld, rotated), { token: TOKEN, needsReseal: true });
    const { github, changed } = sealGithubMetadata(
        { token: sealedUnderOld, username: 'u' },
        rotated,
    );
    assert.equal(changed, true);
    assert.ok((github.token as string).startsWith(`enc:v1:${rotated[0].id}:`));
    assert.equal(openGithubToken(github.token as string, rotated).needsReseal, false);
});

test('sealGithubMetadata seals plaintext and leaves a current seal and other fields alone', () => {
    const keys = parseGithubTokenKeys(newKey(), 'production');
    const first = sealGithubMetadata({ token: TOKEN, username: 'octocat', id: '1' }, keys);
    assert.equal(first.changed, true);
    assert.equal(first.github.username, 'octocat');
    const second = sealGithubMetadata(first.github, keys);
    assert.equal(second.changed, false);
    assert.equal(second.github.token, first.github.token);
    assert.equal(sealGithubMetadata({ username: 'no-token' }, keys).changed, false);
});

test('key policy: required in production, dev fallback only for development/test', () => {
    assert.throws(() => parseGithubTokenKeys('', 'production'), GithubTokenCryptoError);
    assert.throws(() => parseGithubTokenKeys(undefined, 'staging'), GithubTokenCryptoError);
    assert.ok(parseGithubTokenKeys('', 'test')[0].key.equals(DEV_FALLBACK_KEY));
    // Pinned in test_github_token_crypto.py too: both languages share one dev key.
    assert.equal(parseGithubTokenKeys('', 'test')[0].id, 'ebcfc52f');
    assert.ok(parseGithubTokenKeys(undefined, 'development')[0].key.equals(DEV_FALLBACK_KEY));
    assert.throws(
        () => parseGithubTokenKeys(b64(DEV_FALLBACK_KEY), 'production'),
        GithubTokenCryptoError,
    );
    assert.throws(() => parseGithubTokenKeys('CHANGE_ME', 'production'), GithubTokenCryptoError);
    assert.throws(
        () => parseGithubTokenKeys(b64(randomBytes(16)), 'production'),
        GithubTokenCryptoError,
    );
    const urlsafe = randomBytes(32).toString('base64url');
    assert.equal(parseGithubTokenKeys(urlsafe, 'production').length, 1);
});
