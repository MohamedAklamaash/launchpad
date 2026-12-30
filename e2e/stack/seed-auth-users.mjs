// Runs inside the auth-service container (test.sh copies it in). Signs in a set of fresh, test-only
// users the way the GitHub callback does (UserFacadeService.upsertUser: user row with a verified
// email, personal organization, mirrors told). Real GitHub OAuth cannot run on a demo stack, so this
// is the stand-in for "this person just signed in with GitHub".
// The email carries E2E_RUN_ID so every run gets accounts no earlier run has touched.
// The `legacy` user is a GitHub account from before accounts existed: its account_id is cleared again.
// Also issues the `expired` user an invitation to the demo organization and ages it past its expiry.
// Prints one line: E2E_AUTH_USERS {"run_id", "users": {key: {email, user_name, access_token, refresh_token}}, "expired_token"}.
const D = '/app/services/auth-service/dist';
const { connectToDatabase, closeDatabase } = await import(`${D}/db/sequalize.js`);
const { initModels, Invitation, Organization, User } = await import(`${D}/db/index.js`);
const { InitPublisher, closePublisher } = await import(`${D}/messaging/producer/user-created.message.js`);
const { InitOrgEventsPublisher, closeOrgEventsPublisher } = await import(
    `${D}/messaging/producer/org-events.message.js`
);
const { drainOutboxFully } = await import(`${D}/service/organizations/org-event-outbox.service.js`);
const { UserFacadeService } = await import(`${D}/service/user.facade.service.js`);
const { issueInvitation } = await import(`${D}/service/organizations/invitation.service.js`);

const runId = process.env.E2E_RUN_ID;
if (!/^\d{6,12}$/.test(runId ?? '')) throw new Error('E2E_RUN_ID must be 6 to 12 digits');
const keys = ['newbie', 'existing', 'wrong', 'member', 'github', 'expired', 'retry', 'legacy'];
const orgName = process.env.E2E_ORG_NAME || 'Acme Robotics';

await connectToDatabase();
await initModels();
await InitPublisher();
await InitOrgEventsPublisher();

const users = {};
for (const [i, key] of keys.entries()) {
    const email = `authe2e-${key}-${runId}@e2e.example`;
    const user_name = `authe2e-${key}-${runId}`;
    const r = await new UserFacadeService().upsertUser({
        token: 'e2e-no-github-token',
        github_id: `96${runId}${i}`,
        username: user_name,
        avatar_url: 'https://avatars.githubusercontent.com/u/583231?v=4',
        email,
    });
    users[key] = {
        email,
        user_name,
        access_token: r.access_token ?? r.accessToken,
        refresh_token: r.refresh_token ?? r.refreshToken,
    };
}
await User.update({ account_id: null }, { where: { email: users.legacy.email } });
const org = await Organization.findOne({ where: { name: orgName } });
if (!org) throw new Error(`organization ${orgName} not found: run the demo seed first`);
const { token: expiredToken, invitation } = await issueInvitation({
    organizationId: org.id,
    email: users.expired.email,
    role: 'viewer',
    invitedByAccountId: org.owner_account_id,
});
await Invitation.update({ expires_at: new Date(Date.now() - 60_000) }, { where: { id: invitation.id } });
try {
    await drainOutboxFully();
} catch (e) {
    console.error('org outbox drain:', e.message);
}
await new Promise((res) => setTimeout(res, 2000));
process.stdout.write(`E2E_AUTH_USERS ${JSON.stringify({ run_id: runId, users, expired_token: expiredToken })}\n`);
await closePublisher();
await closeOrgEventsPublisher();
await closeDatabase();
process.exit(0);
