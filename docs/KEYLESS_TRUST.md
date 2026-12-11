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

Signing keys: `LAUNCHPAD_OIDC_SIGNING_KEYS`, a comma list of RSA keys (at least 2048 bits), each
sealed with AES-256-GCM under `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` (`enc:v1:`, the same envelope
as `GITHUB_TOKEN_ENCRYPTION_KEYS`) or a `file:` reference to a 0600 PEM. The first key signs and
every key is published, so a new key can be published before it signs. The `kid` is the key's
RFC 7638 thumbprint. Operator steps and rotation: `deploy/ec2/RUNBOOK.md` §4f.

The issuer is provider-neutral: the adapter chooses audience and subject. GCP Workload Identity
Federation and Azure federated identity credentials can trust the same issuer later (audiences
`//iam.googleapis.com/...` and `api://AzureADTokenExchange`).

## Threat model

Assets: the signing keys (whoever holds one can mint a token for any connected infrastructure);
minted tokens (each is a 5-minute credential for one infrastructure's role); the issuer URL (every
customer's OIDC provider is named after it).

| Threat | Mitigation | Residual risk |
|---|---|---|
| Signing key stolen from the host | Sealed at rest; held only in infrastructure-service memory; never logged, never in a response; startup validation reports errors without key material | Anyone with the host's env file has both the sealed key and `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS`; a `file:` key from a secret store narrows that. Compromise spans every keyless customer until the key is rotated out (RUNBOOK §4f) |
| Token stolen in transit or from a log | Only ever sent from infrastructure-service to STS over TLS; not logged; `MintedToken` hides it from `repr`; 5-minute lifetime | STS does not deduplicate `jti`: a stolen token can be replayed until it expires, for that one infrastructure only |
| Token for infrastructure A used against B's role | B's trust policy requires `sub = infra:<B>`; A's token says `infra:<A>` | None beyond a wrong trust policy, which the evidence pack's live diff reports |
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
- Not done: a mint-volume metric and alert (`provider_auth_mint_total` in F10's risk list).

## What was verified, and how

- Unit tests (`api/tests/test_oidc_issuer.py`) play the relying party: they fetch the JWKS from the
  endpoint and verify tokens the way STS does. They cover wrong audience, expiry, an unknown key,
  key rotation, file permissions, inline PEMs and the startup checks.
- Not yet verified against real AWS: whether STS accepts the discovery document and the tokens.
  The Floci emulator lane exercises the AssumeRoleWithWebIdentity plumbing but does not prove
  signature checks (see the Floci section when it lands).
