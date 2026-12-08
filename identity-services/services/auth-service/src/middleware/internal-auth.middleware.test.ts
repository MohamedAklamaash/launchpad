import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import type { Request, Response } from 'express';
import { CreateInternalAuthMiddleware } from '@launchpad/common';

const TOKEN = 'a'.repeat(32);
const EXEMPT = ['/api/v1/liveness', '/api/v1/user/login', '/api/v1/docs/'];

const run = (path: string, headers: Record<string, string | string[]> = {}, expected = TOKEN) => {
    const middleware = CreateInternalAuthMiddleware(expected, { exemptPaths: EXEMPT });
    const errors: unknown[] = [];
    let nextCalls = 0;
    const logSpy = mock.method(console, 'error', () => {});
    try {
        middleware({ path, headers } as unknown as Request, {} as Response, (err?: unknown) => {
            nextCalls += 1;
            if (err) errors.push(err);
        });
        return { passed: nextCalls === 1 && errors.length === 0, errors, logs: logSpy.mock.calls };
    } finally {
        logSpy.mock.restore();
    }
};

test('a request carrying the right internal token passes', () => {
    assert.equal(run('/api/v1/auth/login', { 'x-internal-token': TOKEN }).passed, true);
});

test('a wrong token of the same length is rejected', () => {
    assert.equal(run('/api/v1/auth/login', { 'x-internal-token': 'b'.repeat(32) }).passed, false);
});

test('tokens of a different length are rejected without throwing', () => {
    assert.equal(run('/api/v1/auth/login', { 'x-internal-token': 'a' }).passed, false);
    assert.equal(run('/api/v1/auth/login', { 'x-internal-token': TOKEN + 'a' }).passed, false);
});

test('a missing header is rejected', () => {
    assert.equal(run('/api/v1/auth/login').passed, false);
});

test('an empty expected token never authenticates an empty header', () => {
    assert.equal(run('/api/v1/auth/login', { 'x-internal-token': '' }, '').passed, false);
});

test('exempt paths pass without a token, with or without a trailing slash', () => {
    assert.equal(run('/api/v1/liveness').passed, true);
    assert.equal(run('/api/v1/liveness/').passed, true);
    assert.equal(run('/api/v1/user/login').passed, true);
    assert.equal(run('/api/v1/docs').passed, true);
});

test('exempt paths match exactly, not by suffix', () => {
    assert.equal(run('/internal/api/v1/liveness').passed, false);
    assert.equal(run('/api/v1/admin/api/v1/user/login').passed, false);
    assert.equal(run('/api/v1/liveness/extra').passed, false);
});

test('rejections log neither the token nor its length', () => {
    const { logs } = run('/api/v1/auth/login', { 'x-internal-token': 'b'.repeat(32) });
    const output = logs.map((call) => call.arguments.join(' ')).join('\n');
    assert.doesNotMatch(output, /length/i);
    assert.doesNotMatch(output, /b{8}/);
});
