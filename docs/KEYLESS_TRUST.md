# Keyless trust: Launchpad as an OIDC identity provider

Owner direction (2026-12-11): Launchpad itself is only the dashboard and API at
`https://launchpad1.aklamaash.me`. It must not need an AWS account or AWS keys of its own to reach a
customer's account. This document covers the trust half of that: how Launchpad gets temporary
credentials in a customer's account without a platform IAM user.

## How it works

1. Launchpad runs an OpenID Connect issuer at its dashboard origin
   (`LAUNCHPAD_OIDC_ISSUER`, `api/services/oidc_issuer.py` in infrastructure-service):
   - `GET /.well-known/openid-configuration`: the discovery document;
   - `GET /.well-known/jwks.json`: the public signing keys.
   Caddy maps both to the gateway's `/api/oidc/*`, which proxies to infrastructure-service.
2. The customer's setup script creates an **IAM OIDC identity provider** for that issuer in their
   account (audience `sts.amazonaws.com`) and gives `LaunchpadDeploymentRole` a trust policy that
   accepts only tokens whose `aud` is `sts.amazonaws.com` and whose `sub` is `infra:<infrastructure id>`.
   The `sub` condition is the ExternalId equivalent: it binds the role to one Launchpad
   infrastructure.
3. When Launchpad needs credentials, infrastructure-service signs a 5-minute token
   (`iss` = the issuer, `aud` = `sts.amazonaws.com`, `sub` = `infra:<id>`, plus `iat`, `nbf`, `exp`,
   `jti`) and calls `sts:AssumeRoleWithWebIdentity`. That call is unsigned: no AWS credentials are
   involved. STS fetches the JWKS, checks the signature, `iss`, `aud`, `exp` and the trust
   conditions, and returns temporary credentials for the role.

## Trust modes and migration

Both modes coexist. Each AWS infrastructure records its mode in `provider_identity.trust_mode`
(`api/cloud_providers/aws/trust.py`):

| Mode | How Launchpad assumes the role | Needs |
|---|---|---|
| `external_id` | the platform IAM user calls `sts:AssumeRole` with `ExternalId` = infrastructure id | `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` |
| `web_identity` | infrastructure-service signs a token and calls `sts:AssumeRoleWithWebIdentity` | `LAUNCHPAD_OIDC_ISSUER`, `LAUNCHPAD_OIDC_SIGNING_KEYS` |

- An infrastructure without a recorded mode is `external_id`: every infrastructure connected before
  keyless trust keeps working unchanged.
- New infrastructures are offered `default_trust_mode()`: `web_identity` once the issuer is
  configured, unless `AWS_DEFAULT_TRUST_MODE=external_id` (rollback). `/capabilities` and each
  infrastructure's `provider_trust` field tell the dashboard which command to render.
- The setup script reports the mode it installed (`trust_mode` on both callbacks). Launchpad
  records `web_identity` only after it has assumed the role that way: on onboarding, or on a
  refresh callback (the migration). If that fails, nothing changes and the script is told to retry.
- A refresh from an old script that reports `external_id` for a keyless infrastructure is refused
  (`trust_mode_mismatch`), unless the operator rolled back with `AWS_DEFAULT_TRUST_MODE`.
- Production needs no platform AWS values for trust once keyless is the default: the settings
  guard, `check-platform-ready` and `check-env.sh` stop requiring them. External_id infrastructures
  on such a deployment then fail with *Platform AWS is not configured* until they are migrated.

application-service never holds the signing key. For keyless infrastructures it gets temporary
credentials from infrastructure-service's internal `POST internal/infrastructures/session-credentials/`
(`X-INTERNAL-TOKEN`, never routed by the gateway; optional session policy that can only narrow, used by
the scoped ECR push credential). If an `external_id` AssumeRole is refused, it tries that broker once,
covering a migration its mirrored copy of the infrastructure has not seen yet.

Signing keys: `LAUNCHPAD_OIDC_SIGNING_KEYS`, a comma list of RSA keys (at least 2048 bits), each
sealed with AES-256-GCM under `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` (`enc:v1:`, the same envelope
as `GITHUB_TOKEN_ENCRYPTION_KEYS`) or a `file:` reference to a 0600 PEM. The first key signs and
every key is published, so a new key can be published before it signs. The `kid` is the key's
RFC 7638 thumbprint. Operator steps and rotation: `deploy/ec2/RUNBOOK.md` §4g.

The issuer is provider-neutral: the adapter chooses audience and subject. GCP Workload Identity
Federation and Azure federated identity credentials can trust the same issuer later (audiences
`//iam.googleapis.com/...` and `api://AzureADTokenExchange`).

## Threat model

Assets: the signing keys (whoever holds one can mint a token for any connected infrastructure);
minted tokens (each is a 5-minute credential for one infrastructure's role); the issuer URL (every
customer's OIDC provider is named after it).

| Threat | Mitigation | Residual risk |
|---|---|---|
| Signing key stolen from the host | Sealed at rest; held only in infrastructure-service memory; never logged, never in a response; startup validation reports errors without key material | Anyone with the host's env file has both the sealed key and `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS`; a `file:` key from a secret store narrows that. Compromise spans every keyless customer until the key is rotated out and AWS stops using its cached copy, for which AWS documents no upper bound (RUNBOOK §4g, *Compromise*) |
| Token stolen in transit or from a log | Only ever sent from infrastructure-service to STS over TLS; not logged; `MintedToken` hides it from `repr`; 5-minute lifetime | STS does not deduplicate `jti`, and IAM accepts a token up to 5 minutes past `exp` for clock skew ([AWS](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_oidc.html)): a stolen token can be replayed for up to about 10 minutes after it was minted, for that one infrastructure only |
| Token for infrastructure A used against B's role (for example a tenant creating an infrastructure with someone else's account id) | B's trust policy requires `sub = infra:<B>`; A's token says `infra:<A>`. Because STS would accept any subject if a role trusted the issuer with `aud` only, Launchpad reads the role's trust policy with every new session and refuses one unless each statement trusting its issuer uses `StringEquals` with exactly `aud = sts.amazonaws.com` and exact `infra:<id>` subjects including this one (`trust.verify_web_identity_trust`) | A session is obtained before the check refuses it; it is discarded unused |
| Token used for another audience or cloud | `aud` is pinned per adapter and checked by the trust policy (and by STS against the provider's client id list) | — |
| Forged token, unknown key | STS verifies against the published JWKS only | — |
| Issuer endpoints hijacked (DNS, TLS, Caddy) | AWS validates the issuer's TLS certificate against its trusted root CAs; HSTS; endpoints serve only public data | Someone who controls `launchpad1.aklamaash.me` can publish their own key and mint tokens. This is the same trust root as the dashboard itself |
| JWKS leaks private material | The JWKS is built from public numbers only; a test asserts only `kty use alg kid n e` appear | — |
| Endpoints used for abuse or DoS | GET only, no input, no database access, `Cache-Control: public, max-age=300`, no rate limit (STS fetches from many addresses; a limit would break onboarding) | Load on infrastructure-service, the same as any public static route |
| Misconfiguration (http issuer, trailing slash, port, mixed case) | Validated at startup outside `MODE=dev`; `check-env.sh` also checks it matches `SITE_ADDRESS` | Changing the issuer later breaks every keyless infrastructure until its customer re-runs the script |
| Key rotation breaks trust | Publish-before-sign rotation with several JWKS keys; tests cover a token signed before the switch verifying after it | AWS documents no JWKS cache lifetime, so the RUNBOOK waits a day before signing with a new key |

## Security review of the issuer endpoints

- Public, unauthenticated, GET only (405 otherwise). Exempt from the JWT middleware and from
  `X-INTERNAL-TOKEN`, which is correct for public metadata. Listed as `public` in the gateway's route
  authorization table and in the tenant-isolation exemptions.
- No input is read: no path parameters, query or body. Responses come from configuration only.
- 404 when the issuer is off, 503 with no detail when its configuration is unreadable (the cause
  goes to the service log, without key material). Neither is cached.
- The responses carry only the issuer URL, algorithm metadata and RSA public numbers.
- Minting has no public route at all. Callers are inside infrastructure-service.
- Caddy routes the two exact paths only; every other `/.well-known/*` path still reaches the
  frontend. The site-wide CSP and security headers apply to the JSON as well, which is harmless.
- The internal session-credentials broker hands out temporary credentials for any keyless
  infrastructure. Besides `X-INTERNAL-TOKEN` (which every service holds) it requires
  `SESSION_BROKER_TOKEN`, a second secret only application-service and infrastructure-service have
  (`check-env.sh` refuses it anywhere else), so a compromised gateway, notification or payment
  service cannot use it. It refuses demo, exited, unconnected and `external_id` infrastructures,
  and returns `Cache-Control: no-store`.
- The evidence pack's live trust diff, the exit export's revocation steps and nuke's trust clean-up
  understand both modes: for a keyless infrastructure the binding checked, documented and removed is
  its `infra:<id>` subject, and Launchpad's own statement for a sibling infrastructure on a shared
  role (either mode) is not reported as drift. When the last Launchpad role in an account is removed (Nuke's
  role teardown or `delete_aws_role.sh`), the IAM OIDC provider for Launchpad's issuer is deleted
  too, but only when `create_aws_role.sh` created it (tag `launchpad:managed-by=create_aws_role.sh`)
  and no remaining role's trust policy names it; a customer's own provider is never touched.
- Two Launchpad installs (two issuers) can share one account and its `LaunchpadDeploymentRole`.
  `create_aws_role.sh` carries over, unchanged, every trust statement whose federated principal is another
  issuer and whose subjects are all `infra:<id>`; it only adds or refreshes this infrastructure's own
  statements, and still warns about (and replaces) statements that are not Launchpad's. Delete everything asks
  the account whether it is the last user, not only Launchpad's database: the shared role, policy, state bucket and
  lock table stay while the live trust policy names another `infra:<id>` subject or ExternalId (or a statement
  bound to no single infrastructure), while the state bucket or lock table holds another infrastructure's state,
  or while another infrastructure row exists for the account. Anything it cannot read counts as shared. Its own
  trust subject and state are always removed. The verify step ignores instances that are shutting down or
  terminated, and volumes that go with them, which the tag index keeps listing for a while.
- Not done: a mint-volume metric and alert (`provider_auth_mint_total` in F10's risk list).

## What was verified, and how

- Unit tests play the relying party. `test_oidc_issuer.py` fetches the JWKS from the endpoint and
  verifies tokens the way STS does (wrong audience, expiry, unknown key, rotation, file permissions,
  inline PEMs, startup checks). `test_aws_keyless_trust.py` adds a fake STS that enforces the trust
  policy (another infrastructure's subject, replay window, expiry, rotation with a cached JWKS) and
  Launchpad's own trust-policy check (aud-only, StringLike, wildcard and foreign subjects refused).
- `create_aws_role.sh` keyless mode: stubbed-CLI tests (`app_scripts/tests/test_multi_infra_trust_policy.sh`)
  and a run with the real AWS CLI against Floci 2.6.0 (2026-12-16): first keyless onboarding, a second
  infrastructure appended to `:sub`, migration of an ExternalId infrastructure (its ExternalId removed
  only after the callback succeeded), and an ExternalId run on the mixed role keeping the keyless
  statement. Launchpad's boto3 path against Floci: unsigned AssumeRoleWithWebIdentity, then
  `iam:GetRole` with that session; a subject the role does not list was refused by Launchpad.
- **Floci does not enforce web identity at all** (any token gets credentials), so STS's signature,
  audience, subject and expiry checks were never exercised against an emulator.
- **Not verified against real AWS.** Before relying on it: create an infrastructure on a real
  account, run the keyless command, and confirm (1) onboarding succeeds; (2) a token for another
  infrastructure is denied by STS on this role; (3) an aud-only trust policy is refused by Launchpad;
  (4) rotation per RUNBOOK §4g keeps sessions working; (5) Cloudflare does not challenge
  `/.well-known/*` (STS reports `InvalidIdentityToken` or `IDPCommunicationError` if it does).
