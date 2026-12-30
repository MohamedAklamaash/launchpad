# Sign-in methods

Launchpad signs people in three ways: GitHub, Google, and email with a password. GitHub is always on.
The other two are platform flags that default off, so a deployment changes nothing until the owner turns them on.

| Flag (auth-service) | Default | Needs |
|---|---|---|
| `EMAIL_SIGNUP_ENABLED` | off | `ORGS_ENABLED` (on by default) |
| `GOOGLE_SIGNIN_ENABLED` | off | `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` |

`GET /api/auth/methods` (public) returns `{github, google, email_signup}` and is what the login page reads. The page also reads a list of enabled methods (`[{id, label}]`, bare or under `methods`/`providers`) so a provider added later needs a mark in `lib/source-marks.ts` and nothing else: `lib/sign-in-methods.ts` turns both shapes into one list of buttons, and a provider's sign-in starts at `/api/user/<id>/login` (`/api/user/login` for GitHub).

The login page is one centred card: a `Continue with <provider>` button per enabled method, an `or` divider and the email form. Creating an account is a second state of the same card (email, then a password checked as you type, then the code from the email); the password is held in the page and sent with the code, never with the sign-up request. The method used last in this browser carries a **Last used** chip (`localStorage`, ignored when blocked). A provider redirect that ends in `?error=account_exists` shows "This email already has an account" and focuses the control to use (`&method=<id>` names a provider when the server knows it); a password attempt never says whether an address exists.
`google` is true only when the flag is on and both Google values are set; with the flag on and a value missing
the service logs an error at startup and Google stays off. Signing in with an existing email and password is
always available, because invitees and earlier accounts use it.

## Google

Create a Web application OAuth client in Google Cloud. Authorized redirect URI:
`https://<your host>/api/user/google/callback` (override with `GOOGLE_REDIRECT_URI`). Set `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in `deploy/ec2/env/auth.env`; they are never logged or returned.

The flow is OpenID Connect authorization code with PKCE (S256), a signed single-use `state` cookie and a nonce.
The ID token must pass: RS256 signature from Google's JWKS (refetched once when the `kid` is unknown), issuer, audience,
expiry, nonce, and `email_verified=true`. An unverified Google email is refused before anything is written.

`GOOGLE_DISCOVERY_URL` points the service at a different OIDC provider and exists only for the fake IdP in tests.
The service refuses to start with it set when `DEPLOY_ENV=production` (the default).

## Linking rule

One verified email is one account: `account_id` is the UUIDv5 of the normalised email, and one account has one
credential row, because the personal org is derived from the row id. A method that arrives with a verified email
attaches to the existing row. It never creates a second one.

| Arrives by | Existing row for that verified email | Result |
|---|---|---|
| Google | GitHub/Google row (`users`) linked to the account | same row, same `sub`, same org scope; the Google subject is recorded in `auth_identities` |
| Google | verified email-and-password row (`invited_users`) | signs in as that row |
| Google | legacy row (`users` or verified `invited_users`) with no `account_id` | linked to the account in place when no other row holds it, then signs in as that row; refused (`account_conflict`) when another row already holds the account |
| Google | row linked to a different account | refused (`account_conflict`) |
| Google | a different Google subject is already linked | refused (`account_conflict`) |
| GitHub | Google-created row | binds the GitHub identity to it |
| GitHub | verified email-and-password row that has not connected GitHub | refused (`account_exists`): sign in another way, then connect GitHub in Settings |
| GitHub | email-and-password or Google account that connected this GitHub (below) | signs in as that same row, whatever email GitHub reports |
| Email sign-up | any account or pending invitation for the address | same `202` as a new address; the owner gets a "sign in instead" email, no row is created |

Unverified email is never a link key. GitHub counts an email only when `/user/emails` lists it as verified; when that
call fails there is no email and the account gets the `@users.noreply.github.com` placeholder. Google needs
`email_verified=true`. An email-and-password account is unusable until its address is verified.

## Connecting GitHub to a signed-in account

Signing in and connecting a source are separate. Any signed-in account can connect GitHub from Settings > Connected
sources (or from the New application wizard when GitHub cannot list repositories), whichever way it signed in.

1. `POST /api/user/github/link` (session JWT only; API tokens are refused) returns `{url}`, a short-lived address on the
   callback host. Its `ticket` is a state signed with `JWT_SECRET` that carries the account row's id.
2. Opening it sets the `github_link_state` cookie (`__Host-` on HTTPS) to that state and redirects to GitHub with the same
   state and `redirect_uri=<GITHUB_REDIRECT_URI>/link`. GitHub accepts a path below the registered callback, so the OAuth app
   needs no second URL.
3. `GET /api/user/callback/link` needs the state in the query to equal the cookie, a valid signature and under 10 minutes.
   The account is the row named by the signed state, never an email match. Then the GitHub id is checked and the result
   lands on `/dashboard/settings?github=linked` or `?github_error=<code>`.

Where it lands: a `users` row keeps `metadata.github` as ever. A verified email-and-password row (`invited_users`) gets the
same `metadata.github` in a `metadata` column (added at start-up, nullable) and an `auth_identities` row
(`provider=github`, `subject=<github id>`), so a later "Continue with GitHub" signs in as that row. The sealed token is
republished to application-service in the registered event, so repository browsing and builds read it as before.

Refused, with the code shown in Settings: `github_in_use` (that GitHub id is bound to another row, or its verified email is
another account's address), `github_other_account` (this account already has a different GitHub),
`link_no_account` (no verified account behind the session). Nothing is written on a refusal. An unverified GitHub email is
never used. GitHub's `repo` scope is requested, as at sign-in.

Disconnect (`DELETE /api/user/github/link`) forgets the token and republishes. On a password row it also removes the GitHub
identity and metadata. On a GitHub-sign-in row it keeps the id (so "Continue with GitHub" still finds the row) and drops
only the token. It does not revoke the grant at GitHub: do that at github.com/settings/applications.

`GITHUB_WEB_URL` and `GITHUB_API_URL` point the service at another host and exist only for the fake GitHub in e2e/stack;
the service refuses to start with either set when `DEPLOY_ENV=production`.

## Pre-account-takeover

- The password is chosen when the emailed code is verified, never at sign-up. An unverified row holds a random hash
  nobody knows, so pre-registering someone else's address gains nothing, and a victim who later verifies sets their own.
- When a verified GitHub or Google sign-in proves an address, any unverified email sign-up for it is deleted with its
  codes and sessions.
- Unverified legacy invitation rows (made by an inviter) are left alone; their inviter-chosen password already dies at
  first verification.

## Email sign-up

`POST /api/auth/signup {email, user_name}` always answers `202`. A new address gets a 6-digit code (10 minutes);
verify with `POST /api/auth/authenticate-with-otp {email, otp, new_password}` (the password is required for these
accounts; the clickable-link `GET` form is refused). Limits per hour: `SIGNUP_MAX_PER_EMAIL_PER_HOUR` (3) per address
and `SIGNUP_MAX_PER_IP_PER_HOUR` (20) per client IP (throttled requests send nothing and answer the same), 5 wrong codes per 10 minutes, and the existing 10-failure
sign-in lockout per address. The gateway forwards the real client IP (`RATE_LIMIT_TRUSTED_PROXY_HOPS`).
Forgot, reset and change password are the existing flows and revoke sessions as before.

## Invitations

Accepting an organization invitation still needs a verified credential whose email equals the invited email, whichever
method created it.

## Known limits

- Real GitHub and Google were not exercised by the connect flow or the sign-in changes: they are verified against fakes
  (a fake GitHub and a fake Google IdP in `e2e/stack`, mocked HTTP in the auth-service tests).
- A legacy `users` row with no `account_id` is linked the way `account-backfill.plan.ts` already treats it: its stored
  email is trusted as verified. Only the row that holds that email is linked, and only when no other row holds the account.
- Disconnecting GitHub does not revoke the OAuth grant at GitHub, and on a GitHub-sign-in account the GitHub id stays bound.
- The GitHub tokens of password accounts are resealed lazily on `/me`; `backfill-github-tokens` only scans `users`.
- Sign-in lockout stays per address (10 failures in 15 minutes, as before). Per-IP limits are the gateway's global
  one and the sign-up caps above; there is no per-IP login lockout.
- The flags and Google values are read at runtime from `/api/auth/methods`: flipping them needs a service restart,
  not a frontend rebuild.
