// Runs inside the auth-service container (test.sh copies it in). Signs in a second, test-only user
// the way a GitHub login does, and issues them an invitation to the demo organization with E2E_ROLE.
// Prints one line: E2E_MEMBER {"access_token","refresh_token","invitation_token","role"}.
// The suite accepts the invitation through the public API, so acceptance itself is exercised.
// On a re-run the user is already a member: issueInvitation answers 409 and invitation_token is null.
const D = '/app/services/auth-service/dist';
const { connectToDatabase, closeDatabase } = await import(`${D}/db/sequalize.js`);
const { initModels, Organization } = await import(`${D}/db/index.js`);
const { InitPublisher, closePublisher } = await import(`${D}/messaging/producer/user-created.message.js`);
const { InitOrgEventsPublisher, closeOrgEventsPublisher } = await import(
    `${D}/messaging/producer/org-events.message.js`
);
const { drainOutboxFully } = await import(`${D}/service/organizations/org-event-outbox.service.js`);
const { UserFacadeService } = await import(`${D}/service/user.facade.service.js`);
const { issueInvitation } = await import(`${D}/service/organizations/invitation.service.js`);

const role = process.env.E2E_ROLE;
const orgName = process.env.E2E_ORG_NAME || 'Acme Robotics';
if (!['admin', 'developer', 'viewer'].includes(role)) throw new Error(`E2E_ROLE must be admin, developer or viewer (got ${role})`);

await connectToDatabase();
await initModels();
await InitPublisher();
await InitOrgEventsPublisher();

const email = `e2e-${role}@e2e.example`;
const user = await new UserFacadeService().upsertUser({
    token: 'e2e-no-github-token',
    github_id: { admin: '97000000101', developer: '97000000102', viewer: '97000000103' }[role],
    username: `e2e-${role}`,
    avatar_url: 'https://avatars.githubusercontent.com/u/583231?v=4',
    email,
});
const org = await Organization.findOne({ where: { name: orgName } });
if (!org) throw new Error(`organization ${orgName} not found: run the demo seed first`);
let token = null;
try {
    ({ token } = await issueInvitation({ organizationId: org.id, email, role, invitedByAccountId: org.owner_account_id }));
} catch (e) {
    if (e.statusCode !== 409) throw e;
}
try {
    await drainOutboxFully();
} catch (e) {
    console.error('org outbox drain:', e.message);
}
await new Promise((res) => setTimeout(res, 2000));
process.stdout.write(
    `E2E_MEMBER ${JSON.stringify({
        access_token: user.access_token ?? user.accessToken,
        refresh_token: user.refresh_token ?? user.refreshToken,
        invitation_token: token,
        role,
    })}\n`,
);
await closePublisher();
await closeOrgEventsPublisher();
await closeDatabase();
process.exit(0);
