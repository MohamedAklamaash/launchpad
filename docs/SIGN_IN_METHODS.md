# Sign-in methods

Launchpad signs people in three ways: GitHub, Google, and email with a password. GitHub is always on.
The other two are platform flags that default off, so a deployment changes nothing until the owner turns them on.

| Flag (auth-service) | Default | Needs |
|---|---|---|
| `EMAIL_SIGNUP_ENABLED` | off | `ORGS_ENABLED` (on by default) |
| `GOOGLE_SIGNIN_ENABLED` | off | `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` |

`GET /api/auth/methods` (public) returns `{github, google, email_signup}` and is what the login page reads.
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
| Google | row exists but is not linked to the account | refused (`account_conflict`) |
| Google | a different Google subject is already linked | refused (`account_conflict`) |
| GitHub | Google-created row | binds the GitHub identity to it |
| GitHub | verified email-and-password row and no `users` row | refused (`account_exists`): GitHub needs its own row to hold the token, and one account may not have two |
| Email sign-up | any account or pending invitation for the address | same `202` as a new address; the owner gets a "sign in instead" email, no row is created |

Unverified email is never a link key. GitHub counts an email only when `/user/emails` lists it as verified; when that
call fails there is no email and the account gets the `@users.noreply.github.com` placeholder. Google needs
`email_verified=true`. An email-and-password account is unusable until its address is verified.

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

- An email-and-password account cannot add GitHub: GitHub sign-in needs its own row to hold the repo token, and one
  account has one row. A Google-first or GitHub-first account can. Merging the two rows is not built.
- A `users` row with no `account_id` (a GitHub user who has not signed in since accounts were backfilled) is refused
  by Google with `account_conflict`; signing in with GitHub once links it.
- Sign-in lockout stays per address (10 failures in 15 minutes, as before). Per-IP limits are the gateway's global
  one and the sign-up caps above; there is no per-IP login lockout.
- The flags and Google values are read at runtime from `/api/auth/methods`: flipping them needs a service restart,
  not a frontend rebuild.
