import { createHmac, randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';

export const SECRET = process.env.FIXTURE_JWT_SECRET || 'launchpad-ui-review-fixture-secret';

export const USER = {
  id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a01',
  accountId: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a02',
  email: 'maya@acme-robotics.example',
  userName: 'Maya Chen',
  role: 'super_admin',
};

export const ORG_TEAM_ID = '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5b01';
export const ORG_PERSONAL_ID = '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5b02';

const SEVEN_DAYS = 7 * 24 * 3600;
const THIRTY_DAYS = 30 * 24 * 3600;

const b64url = (input) => Buffer.from(input).toString('base64url');

export function signJwt(payload) {
  const head = b64url(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const body = b64url(JSON.stringify(payload));
  const sig = createHmac('sha256', SECRET).update(`${head}.${body}`).digest('base64url');
  return `${head}.${body}.${sig}`;
}

export function decodeJwt(token) {
  try {
    return JSON.parse(Buffer.from(String(token).split('.')[1], 'base64url').toString('utf8'));
  } catch {
    return null;
  }
}

export function forgeTokens(orgId = ORG_TEAM_ID) {
  const now = Math.floor(Date.now() / 1000);
  const accessToken = signJwt({
    sub: USER.id,
    email: USER.email,
    user_name: USER.userName,
    role: USER.role,
    org_id: orgId,
    account_id: USER.accountId,
    auth_time: now,
    iat: now,
    exp: now + SEVEN_DAYS,
  });
  const refreshToken = signJwt({ sub: USER.id, tokenId: randomUUID(), org_id: orgId, iat: now, exp: now + THIRTY_DAYS });
  return { accessToken, refreshToken };
}

function main() {
  const base = (process.env.FRONTEND_URL || 'http://localhost:3000').replace(/\/$/, '');
  const org = process.argv.includes('--personal') ? ORG_PERSONAL_ID : ORG_TEAM_ID;
  const { accessToken, refreshToken } = forgeTokens(org);
  console.log(`ACCESS_TOKEN=${accessToken}`);
  console.log(`REFRESH_TOKEN=${refreshToken}`);
  console.log('');
  console.log(`${base}/auth/callback#access_token=${accessToken}&refresh_token=${refreshToken}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
