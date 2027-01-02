const D = '/app/services/auth-service/dist';
const { connectToDatabase, closeDatabase } = await import(`${D}/db/sequalize.js`);
const { initModels } = await import(`${D}/db/index.js`);
const { InitPublisher, closePublisher } = await import(`${D}/messaging/producer/user-created.message.js`);
const { InitOrgEventsPublisher, closeOrgEventsPublisher } = await import(
    `${D}/messaging/producer/org-events.message.js`
);
const { drainOutboxFully } = await import(`${D}/service/organizations/org-event-outbox.service.js`);
const { UserFacadeService } = await import(`${D}/service/user.facade.service.js`);

await connectToDatabase();
await initModels();
await InitPublisher();
await InitOrgEventsPublisher();

const r = await new UserFacadeService().upsertUser({
    token: 'demo-mode-no-github-token',
    github_id: process.env.DEMO_GITHUB_ID || '97000000001',
    username: process.env.DEMO_USERNAME || 'aklamaash',
    avatar_url: 'https://avatars.githubusercontent.com/u/583231?v=4',
    email: process.env.DEMO_EMAIL || 'aklamaash@example.test',
});
try {
    await drainOutboxFully();
} catch (e) {
    console.error('org outbox drain:', e.message);
}
await new Promise((res) => setTimeout(res, 2000));
process.stdout.write(
    `DEMO_TOKENS ${JSON.stringify({
        access_token: r.access_token ?? r.accessToken,
        refresh_token: r.refresh_token ?? r.refreshToken,
    })}\n`,
);
await closePublisher();
await closeOrgEventsPublisher();
await closeDatabase();
process.exit(0);
