import { test, expect } from '../support/fixtures.ts';
import { expectSignedInToDashboard } from '../support/auth-flows.ts';
import { authUsers, mailCount, mailEnabled, sixDigitCode, waitForMail } from '../support/mail.ts';
import { ORG_NAME, inviteByEmail, orgIdOf } from '../support/org-invite.ts';
import { CODE_SUBJECT, authMethods, finishSignUp, newPerson, openSignUp, submitSignUp } from '../support/signup.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const runId = () => authUsers()!.run_id;

test.beforeAll(async () => {
  const methods = await authMethods();
  test.skip(!methods?.email_signup, 'EMAIL_SIGNUP_ENABLED is off on this stack');
});

test.describe.configure({ mode: 'serial' });

test.describe('an invitee without an account signs up with email and password', () => {
  test('signing up with the invited address verifies the email and accepts the invitation', async ({ page, anonPage }) => {
    const invitee = newPerson(runId(), 'invitee');
    const link = await inviteByEmail(page, invitee.email);

    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();
    expect(anonPage.url()).not.toContain('token=');

    const seen = await mailCount(invitee.email);
    await anonPage.getByRole('button', { name: 'Create an account' }).click();
    await submitSignUp(anonPage, invitee.email, invitee.password);
    const code = sixDigitCode(await waitForMail(invitee.email, seen, CODE_SUBJECT));
    await finishSignUp(anonPage, code);

    await expectSignedInToDashboard(anonPage);
    await expect(anonPage.getByText(`You joined ${ORG_NAME} as developer.`)).toBeVisible();

    await page.goto(`/dashboard/organizations/${await orgIdOf(page)}/members`);
    await expect(page.getByText(invitee.email.split('@')[0].replace(/[._+-]+/g, ' ')).first()).toBeVisible();
  });

  test('signing up with a different address is told the invitation was sent elsewhere, and does not join', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept/);
    const invited = newPerson(runId(), 'invited');
    const other = newPerson(runId(), 'other');
    const link = await inviteByEmail(page, invited.email);

    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();

    const seen = await mailCount(other.email);
    await anonPage.getByRole('button', { name: 'Create an account' }).click();
    await submitSignUp(anonPage, other.email, other.password);
    const code = sixDigitCode(await waitForMail(other.email, seen, CODE_SUBJECT));
    await finishSignUp(anonPage, code);

    await expect(anonPage.getByRole('heading', { level: 1, name: 'This invitation was sent to a different email' })).toBeVisible();
    await page.goto(`/dashboard/organizations/${await orgIdOf(page)}/members`);
    await expect(page.getByText(other.userName)).toHaveCount(0);
  });

  test('the sign-up form is reachable from the invitation sign-in page without losing the invitation', async ({ page, anonPage }) => {
    const invitee = newPerson(runId(), 'invitee-nav');
    const link = await inviteByEmail(page, invitee.email);
    await anonPage.goto(link);
    await openSignUp(anonPage, anonPage.url());
    await expect(anonPage.getByRole('heading', { name: 'Create your account' })).toBeVisible();
  });
});
