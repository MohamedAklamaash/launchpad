import { mkdirSync, writeFileSync } from 'node:fs';
import { ApiError, api, intoOrg } from './api.ts';
import { CAPABILITIES_FILE, SESSION_COUNT_FILE, STATE_DIR, env, memberFile, rawMembers, rawSessions, sessionFile } from './env.ts';

async function prepare() {
  mkdirSync(STATE_DIR, { recursive: true });
  const sessions = [];
  for (const pair of rawSessions()) sessions.push(await intoOrg(pair, env.orgName()));
  sessions.forEach((s, i) => writeFileSync(sessionFile(i), JSON.stringify(s), { mode: 0o600 }));
  writeFileSync(SESSION_COUNT_FILE, JSON.stringify(sessions.length));
  const capabilities = await api('/infrastructures/capabilities', { token: sessions[0].access_token });
  writeFileSync(CAPABILITIES_FILE, JSON.stringify(capabilities, null, 2));

  for (const m of rawMembers()) {
    if (m.invitation_token) {
      await api('/invitations/accept', { token: m.access_token, body: { token: m.invitation_token } }).catch((e) => {
        if (!(e instanceof ApiError && e.status === 409)) throw e;
      });
    }
    const pair = await intoOrg(m, env.orgName());
    writeFileSync(memberFile(m.role), JSON.stringify(pair), { mode: 0o600 });
  }
}

await prepare();
