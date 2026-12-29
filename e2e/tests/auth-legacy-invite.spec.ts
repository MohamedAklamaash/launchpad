import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { activationLink, accessTokenOf, expectSignedInToDashboard, firstInfraId, inviteLegacyUser, signInWithPassword, STRONG_PASSWORD } from '../support/auth-flows.ts';
import { authUsers, linksIn, mailEnabled } from '../support/mail.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const uniq = () => `${authUsers()!.run_id}-${Date.now().toString(36)}`;

test.describe('legacy invited user (email and password on an infrastructure)', () => {
  test('the invitation email links to this site, the invitee sets a password, signs in, and the same link cannot be used twice', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/authenticate-with-otp/);
    const email = `Legacy.Invitee.${uniq()}@E2E.example`;
    const mail = await inviteLegacyUser(await accessTokenOf(page), email, `legacy-${uniq()}`, await firstInfraId(await accessTokenOf(page)));

    const link = activationLink(mail);
    expect(new URL(link).origin).toBe(new URL(page.url()).origin);
    expect(linksIn(mail).every((l) => l.startsWith(new URL(page.url()).origin))).toBe(true);

    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Confirm your email' })).toBeVisible();
    await expect(anonPage.getByText('10 to 72 characters.')).toBeVisible();
    await expectAccessible(anonPage, 'confirm your email');

    await anonPage.getByLabel('Password (optional)').fill(STRONG_PASSWORD);
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expectSignedInToDashboard(anonPage);

    await anonPage.evaluate(() => localStorage.clear());
    await anonPage.goto(link);
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expect(anonPage).toHaveURL(/\/login\?email=/);
    await expect(anonPage.getByText(/invalid or has expired/i)).toBeVisible();
    await expect(anonPage.getByLabel('Email')).toHaveValue(email);

    await signInWithPassword(anonPage, email, STRONG_PASSWORD);
    await expectSignedInToDashboard(anonPage);
  });

  test('a wrong code in the link sends the invitee to sign in with a plain message', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/authenticate-with-otp/);
    const email = `legacy.wrongcode.${uniq()}@e2e.example`;
    const mail = await inviteLegacyUser(await accessTokenOf(page), email, `legacywc-${uniq()}`, await firstInfraId(await accessTokenOf(page)));
    const real = new URL(activationLink(mail));
    real.searchParams.set('otp', real.searchParams.get('otp') === '000000' ? '000001' : '000000');

    await anonPage.goto(real.toString());
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expect(anonPage).toHaveURL(/\/login\?email=/);
    await expect(anonPage.getByText(/sign-in link is invalid or has expired/i)).toBeVisible();
  });

  test('inviting the same address again sends a fresh activation email that works', async ({ page, anonPage }) => {
    const email = `legacy.resend.${uniq()}@e2e.example`;
    const owner = await accessTokenOf(page);
    const infra = await firstInfraId(owner);
    await inviteLegacyUser(owner, email, `legacyrs-${uniq()}`, infra);
    const second = await inviteLegacyUser(owner, email, `legacyrs-${uniq()}`, infra);

    await anonPage.goto(activationLink(second));
    await anonPage.getByLabel('Password (optional)').fill(STRONG_PASSWORD);
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expectSignedInToDashboard(anonPage);
  });
});
