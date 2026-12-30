# Sign-in methods

Launchpad signs people in five ways: GitHub, Google, GitLab, Bitbucket, and email with a password. GitHub is always on.
The others are platform flags that default off, so a deployment changes nothing until the owner turns them on.

| Flag (auth-service) | Default | Needs |
|---|---|---|
| `EMAIL_SIGNUP_ENABLED` | off | `ORGS_ENABLED` (on by default) |
| `GOOGLE_SIGNIN_ENABLED` | off | `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` |
| `GITLAB_SIGNIN_ENABLED` | off | `GITLAB_CLIENT_ID` and `GITLAB_CLIENT_SECRET` (optional `GITLAB_BASE_URL`) |
| `BITBUCKET_SIGNIN_ENABLED` | off | `BITBUCKET_CLIENT_ID` and `BITBUCKET_CLIENT_SECRET` |

`GET /api/auth/methods` (public) returns `{github, google, email_signup, methods}`; `methods` lists every enabled OAuth method as `{id, label, login_path}` and the login page starts sign-in at `login_path`. The page also reads a list of enabled methods (`[{id, label}]`, bare or under `methods`/`providers`) so a provider added later needs a mark in `lib/source-marks.ts` and nothing else: `lib/sign-in-methods.ts` turns both shapes into one list of buttons, and a provider's sign-in starts at `/api/user/<id>/login` (`/api/user/login` for GitHub).

The login page is one centred card: a `Continue with <provider>` button per enabled method, an `or` divider and the email form. Creating an account is a second state of the same card (email, then a password checked as you type, then the code from the email); the password is held in the page and sent with the code, never with the sign-up request. The method used last in this browser carries a **Last used** chip (`localStorage`, ignored when blocked). A provider redirect that ends in `?error=account_exists` shows "This email already has an account" and focuses the control to use (`&method=<id>` names a provider when the server knows it); a password attempt never says whether an address exists.
`google` is true only when the flag is on and both Google values are set; with the flag on and a value missing
the service logs an error at startup and Google stays off. GitLab and Bitbucket follow the same rule. Signing in with an
existing email and password is always available, because invitees and earlier accounts use it.

GitLab and Bitbucket run through one provider registry in auth-service (`src/service/oauth/`: one descriptor per provider,
generic routes `/api/user/oauth/<id>/...`, no provider branches outside the registry). Google and GitHub predate it and
keep their own routes and services; moving them onto the registry is left for later (the sign-in resolution service is
already shared: `GoogleSignInService` takes the provider id and label as constructor arguments).

## Google

Create a Web application OAuth client in Google Cloud. Authorized redirect URI:
`https://<your host>/api/user/google/callback` (override with `GOOGLE_REDIRECT_URI`). Set `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in `deploy/ec2/env/auth.env`; they are never logged or returned.

The flow is OpenID Connect authorization code with PKCE (S256), a signed single-use `state` cookie and a nonce.
The ID token must pass: RS256 signature from Google's JWKS (refetched once when the `kid` is unknown), issuer, audience,
expiry, nonce, and `email_verified=true`. An unverified Google email is refused before anything is written.

`GOOGLE_DISCOVERY_URL` points the service at a different OIDC provider and exists only for the fake IdP in tests.
The service refuses to start with it set when `DEPLOY_ENV=production` (the default).

## GitLab and Bitbucket

Both are OAuth authorization-code sign-ins that also connect the matching source for deploys (see
[SOURCE_PROVIDERS.md](SOURCE_PROVIDERS.md)). One redirect URI per provider serves sign-in and the Settings connect flow
(the state tells them apart), so each OAuth application registers exactly one URL:

| Provider | Redirect URI to register | Scopes | Application type |
|---|---|---|---|
| GitLab | `https://<your host>/api/user/oauth/gitlab/callback` (override `GITLAB_REDIRECT_URI`) | `read_user api` | confidential, with the `read_user` and `api` scopes ticked |
| Bitbucket | `https://<your host>/api/user/oauth/bitbucket/callback` (override `BITBUCKET_REDIRECT_URI`) | set on the consumer, not per request: `account`, `email`, `repository`, `webhook` | OAuth consumer, with a callback URL |

GitLab: the application lives at gitlab.com or, with `GITLAB_BASE_URL=https://gitlab.example.com`, on a self-managed server.
The base URL must be https and resolve to public addresses only (checked when connecting, so a DNS answer cannot change
between the check and the call); outside `DEPLOY_ENV=production` plain http and private addresses are allowed for tests.
The flow sends an S256 PKCE challenge. The identity is read from `GET /api/v4/user` and `GET /api/v4/user/emails` and counts
only when the primary address has a `confirmed_at`. Access tokens last 2 hours; refresh tokens rotate and are single use.

Bitbucket Cloud: documents no PKCE, so none is sent (state, a signed cookie and a client secret carry the protection).
The token endpoint takes the client id and secret as HTTP Basic. The identity is `GET /2.0/user` (uuid) and
`GET /2.0/user/emails`; only the primary address with `is_confirmed` counts. Access tokens last 2 hours.
`BITBUCKET_WEB_URL` and `BITBUCKET_API_URL` exist only for the fake in `e2e/stack`; the service refuses to start with either
set when `DEPLOY_ENV=production`.

`api` is requested because deploys register push webhooks and post pull request comments; a narrower read-only
sign-in would leave the connection unable to do either. Revoke it at the provider's application settings.

Flow and state: `GET /api/user/oauth/<id>/login` sets a signed single-use state cookie (`__Host-` on HTTPS), the callback
checks it in constant time, the signature and ten minutes of age, and clears it whatever happens. Nothing is exchanged with
the provider before the state passes. A forged, expired, foreign or replayed state lands on `/login?error=oauth_state`.
Failure codes on `/login`: `access_denied`, `oauth_state`, `oauth_missing_code`, `oauth_failed`, `oauth_unavailable`,
`oauth_email_unverified`, `account_conflict`, `account_exists`.

### Source connection made by signing in

After a successful sign-in or Settings connect, auth-service seals the access token and the refresh token with
`GITHUB_TOKEN_ENCRYPTION_KEYS` (AES-256-GCM, AAD `launchpad:source-token:v1:<provider>`, the one application-service
uses for pasted tokens) and hands them to application-service on the `auth.user.registered` event in `source_connections`.
Nothing is kept in auth-service's database and no plaintext token is on the bus. application-service stores one
`SourceCredential` per user, provider and base URL with `token_kind=oauth`, the expiry and a status. Pasting a token stays
available and replaces an OAuth connection (and the other way round).

Refresh on use: when an OAuth token is within two minutes of expiry, application-service takes a row lock, re-reads it,
and asks auth-service (`POST /api/v1/user/oauth/<id>/refresh`, `X-INTERNAL-TOKEN`, not routed by the gateway) to exchange
the refresh token, so the client secret stays in one service. The lock matters because GitLab refresh tokens are single use.
A refusal from the provider marks the connection `needs_reconnect`: Settings shows **Reconnect needed** with a **Reconnect**
button, and listing repositories answers `source_not_connected` until the person signs in with the provider again.
An unreachable auth-service or provider changes nothing: the token is used while it is still valid and the next call tries again.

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
| GitLab or Bitbucket | `users` row (GitHub or Google) linked to the account | same row, same `sub`, same org scope; the identity is recorded in `auth_identities` |
| GitLab or Bitbucket | verified email-and-password row (`invited_users`) | signs in as that row |
| GitLab or Bitbucket | legacy row with no `account_id`, row linked to another account, or a different identity of that provider already linked | as Google: linked in place when free, otherwise refused (`account_conflict`) |
| GitHub | Google-created row | binds the GitHub identity to it |
| GitHub | verified email-and-password row that has not connected GitHub | refused (`account_exists`): sign in another way, then connect GitHub in Settings |
| GitHub | email-and-password or Google account that connected this GitHub (below) | signs in as that same row, whatever email GitHub reports |
| Email sign-up | any account or pending invitation for the address | same `202` as a new address; the owner gets a "sign in instead" email, no row is created |

Unverified email is never a link key. GitLab and Bitbucket count an address only when the provider marks it confirmed; an
unconfirmed address is refused (`oauth_email_unverified`) before anything is written. GitHub counts an email only when `/user/emails` lists it as verified; when that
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

## Connecting GitLab or Bitbucket to a signed-in account

Same shape as connecting GitHub, through the registry: `POST /api/user/oauth/<id>/link` (session JWT only) returns a
short-lived `{url}`; opening it sets the state cookie and redirects to the provider with a state signed over the account
row's id. The callback is the same URI as sign-in; a state with that signature is a link, a plain one is a sign-in, and
neither can stand in for the other. The account is the row named by the signed state, never an email match, so the
provider's email may differ from the account's. Refused with a code shown in Settings: `oauth_in_use` (that identity is
bound to another row, or its confirmed email is another account's address), `oauth_other_account` (this account already
has a different identity at that provider), `link_no_account`. Settings returns with `?source_linked=<id>` or
`?source_error=<code>`. Disconnecting removes the stored connection only (the same **Disconnect** as a pasted token); the
identity stays bound so signing in with the provider still finds the row, and the grant stays at the provider.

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

- GitLab and Bitbucket sign-in were never run against real gitlab.com, a self-managed GitLab or bitbucket.org: they are
  verified against fakes (`e2e/stack/fake-gitlab.py`, `fake-bitbucket.py`, `auth-service/src/test-support/fake-source-idp.ts`).
  What came from the providers' documentation and what is a guess is listed in the pull request that added them; the guesses
  are Bitbucket's `/2.0/user` and `/2.0/user/emails` field names (`uuid`, `is_primary`, `is_confirmed`), whether Bitbucket
  rotates refresh tokens and returns `expires_in`, GitLab's `confirmed_at` on `GET /user` and `/user/emails` for the
  primary address, and whether the sign-in token works for webhooks and comments on a real account.
- The sealed tokens travel on the registered event and are not kept in auth-service: if application-service is down and the
  message is lost, the person signs in (or connects) again. Disconnecting does not revoke the grant at the provider.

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
