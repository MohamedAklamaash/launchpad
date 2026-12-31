import { test } from 'node:test';
import assert from 'node:assert/strict';

process.env.NODE_ENV = 'test';
process.env.INTERNAL_API_TOKEN = 'x'.repeat(32);
process.env.DATABASE_USER_NAME = 'test';
process.env.DATABASE_PASSWORD = 'test';
process.env.DATABASE_HOST = '127.0.0.1';
process.env.DATABASE_PORT = '1';
process.env.DATABASE_NAME = 'test';
process.env.AUTH_DB_URL = 'postgres://test:test@127.0.0.1:1/test';
process.env.JWT_SECRET = 'x'.repeat(32);
process.env.JWT_REFRESH_SECRET = 'y'.repeat(32);
process.env.JWT_EXPIRES_IN = '15m';
process.env.JWT_REFRESH_EXPIRES_IN = '7d';
process.env.GATEWAY_URL = 'http://localhost:8000';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';

const jwt = await import('jsonwebtoken');
const { signAccessToken, verifyAccessToken, signRefreshToken, verifyRefreshToken } =
    await import('@/utils/handle-token');

const BASE_CLAIMS = { sub: 'user-1', email: 'u@example.com', user_name: 'u', role: 'user' };

test('a fresh access token carries the auth_time it was signed with', () => {
    const authTime = Math.floor(Date.now() / 1000) - 5;
    const token = signAccessToken({ ...BASE_CLAIMS, auth_time: authTime });
    const payload = verifyAccessToken(token);
    assert.equal(payload.auth_time, authTime);
});

test('a refresh token carries the auth_time it was signed with, independent of its own iat', () => {
    const authTime = Math.floor(Date.now() / 1000) - 1000;
    const token = signRefreshToken({ sub: 'user-1', tokenId: 'tok-1', auth_time: authTime });
    const payload = verifyRefreshToken(token) as unknown as { auth_time: number; iat: number };
    assert.equal(payload.auth_time, authTime);
    assert.ok(payload.iat > authTime);
});

test('re-signing an access token at refresh time with the original auth_time never advances it', () => {
    const originalLogin = Math.floor(Date.now() / 1000) - 3600;
    const refreshToken = signRefreshToken({
        sub: 'user-1',
        tokenId: 'tok-1',
        auth_time: originalLogin,
    });
    const { auth_time: authTimeFromRefreshToken } = verifyRefreshToken(refreshToken) as {
        auth_time: number;
    };

    const newAccessToken = signAccessToken({ ...BASE_CLAIMS, auth_time: authTimeFromRefreshToken });
    const newPayload = verifyAccessToken(newAccessToken);

    assert.equal(newPayload.auth_time, originalLogin);
    assert.notEqual(newPayload.auth_time, Math.floor(Date.now() / 1000));
});

test('a token with its org_id claim rewritten after signing fails signature verification', () => {
    const token = signAccessToken({ ...BASE_CLAIMS, org_id: 'org-caller-actually-belongs-to' });

    const [headerB64, payloadB64, signatureB64] = token.split('.');
    const payload = JSON.parse(Buffer.from(payloadB64!, 'base64url').toString('utf8'));
    payload.org_id = 'org-caller-wants-to-impersonate';
    const forgedPayloadB64 = Buffer.from(JSON.stringify(payload)).toString('base64url');
    const forgedToken = `${headerB64}.${forgedPayloadB64}.${signatureB64}`;

    assert.throws(() => verifyAccessToken(forgedToken));
});

test('a token re-signed with a different secret (algorithm/key confusion) is rejected', () => {
    const forgedToken = jwt.default.sign(
        { ...BASE_CLAIMS, org_id: 'org-attacker-chose' },
        'attacker-controlled-secret-attacker-controlled-secret',
        { algorithm: 'HS256' },
    );

    assert.throws(() => verifyAccessToken(forgedToken));
});
