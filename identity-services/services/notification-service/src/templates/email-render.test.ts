import { test } from 'node:test';
import assert from 'node:assert/strict';
import { getAuthEmail } from './auth-email.template';
import { getForgotPasswordEmail } from './forgot-password.template';
import { getInfraEmail } from './infra-email.template';
import { ALL_INFRA_EVENTS } from './infra-events';
import { getInvitationEmail } from './invitation.template';
import { emailLogoUrl, publicOrigin } from './email-origin';
import type { RenderedEmail } from './layout';

const EVIL = '<img src=x onerror=alert(1)><script>alert(2)</script>"\'&';
const DASHBOARD = 'https://app.example.com/dashboard';

const all = (): Array<[string, RenderedEmail]> => [
    ['auth', getAuthEmail('https://gw.example.com/auth?a=1&b=2', EVIL)],
    ['forgot-password', getForgotPasswordEmail(EVIL, EVIL)],
    [
        'invitation',
        getInvitationEmail({
            organizationName: EVIL,
            inviterName: EVIL,
            role: 'admin',
            expiresAt: new Date('2030-01-01T00:00:00Z'),
            acceptUrl: 'https://app.example.com/invitations/accept#token=abc',
        }),
    ],
    ...ALL_INFRA_EVENTS.map((event): [string, RenderedEmail] => [
        `infra:${event}`,
        getInfraEmail(event, EVIL, EVIL, 'AccessDenied', DASHBOARD, EVIL),
    ]),
];

test('every template renders non-empty html and plain text', () => {
    for (const [name, mail] of all()) {
        assert.ok(mail.html.startsWith('<!DOCTYPE html>'), name);
        assert.ok(mail.text.trim().length > 20, name);
        assert.ok(
            !/<(table|tr|td|p|div|a|strong|h1)[\s>]|&[a-z]+;/i.test(mail.text),
            `${name} text contains layout markup`,
        );
    }
});

test('every template carries the hosted logo with alt text and dimensions', () => {
    const logo = emailLogoUrl();
    for (const [name, mail] of all()) {
        assert.ok(mail.html.includes(`src="${logo}"`), name);
        assert.match(mail.html, /<img[^>]*width="160"[^>]*height="40"[^>]*alt="Launchpad"/, name);
    }
});

test('the logo path is versioned and never points at localhost', () => {
    assert.match(emailLogoUrl(), /\/brand\/launchpad-email-logo-v\d+\.png$/);
    for (const bad of [
        'http://localhost:3000/dashboard',
        'http://127.0.0.1/dashboard',
        'http://frontend:3000',
        'not a url',
        undefined,
    ]) {
        assert.ok(!/localhost|127\.0\.0\.1|frontend:/.test(publicOrigin(bad)), String(bad));
    }
    assert.equal(publicOrigin('https://app.example.com/dashboard'), 'https://app.example.com');
});

test('user supplied text is HTML-escaped in every template', () => {
    for (const [name, mail] of all()) {
        assert.ok(!mail.html.includes('<img src=x'), name);
        assert.ok(!mail.html.includes('<script'), name);
        assert.ok(!mail.html.includes('onerror=alert(1)>'), name);
    }
});

test('no external stylesheets, scripts, fonts or remote images other than the logo', () => {
    for (const [name, mail] of all()) {
        assert.ok(!/<link[\s>]/i.test(mail.html), `${name} has <link>`);
        assert.ok(!/<script/i.test(mail.html), `${name} has <script>`);
        assert.ok(!/@import|@font-face/i.test(mail.html), `${name} imports external CSS`);
        assert.ok(!/url\(\s*['"]?https?:/i.test(mail.html), `${name} has a remote url()`);
        const sources = [...mail.html.matchAll(/\ssrc="([^"]*)"/g)].map((m) => m[1]);
        assert.deepEqual(sources, [emailLogoUrl()], name);
    }
});

test('structure: 600px max width, light/dark scheme, preheader, plain-link fallback', () => {
    for (const [name, mail] of all()) {
        assert.match(mail.html, /max-width:600px/, name);
        assert.match(mail.html, /<meta name="color-scheme" content="light dark">/, name);
        assert.match(mail.html, /prefers-color-scheme:dark/, name);
        assert.match(mail.html, /<html lang="en"/, name);
        if (mail.html.includes('class="em-btn-bg')) {
            assert.match(mail.html, /copy this link into your browser/, name);
        }
    }
});

test('a non-http call-to-action url is dropped rather than rendered', () => {
    const mail = getAuthEmail('javascript:alert(1)', 'Sam');
    assert.ok(!mail.html.includes('javascript:'));
    assert.ok(!mail.text.includes('javascript:'));
});
