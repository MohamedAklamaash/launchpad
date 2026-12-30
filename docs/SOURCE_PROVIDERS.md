# Source providers: GitLab and Bitbucket next to GitHub

Status: **Beta.** Behind `SOURCE_PROVIDERS_ENABLED` (off by default). Every test talks to a fake server
speaking the providers' documented REST shapes (`application-service/api/tests/source_fakes.py`).
Bitbucket Cloud was never run against bitbucket.org. GitLab's read paths were run once against real
gitlab.com (2026-12-30, see *Verified against gitlab.com*); its write paths were not.

## Turning it on

Set `SOURCE_PROVIDERS_ENABLED=true` in both `infrastructure.env` and `application.env` (`check-env.sh`
refuses a mismatch). `/api/infrastructures/capabilities` then lists `source_providers`
(`github`, `gitlab`, `bitbucket`) with the token help the dashboard shows. With the flag off the list is
`[github]` and nothing changes. An application already created on GitLab or Bitbucket keeps building and
deploying if the flag is later turned off; only new connections and new applications are refused.

## Connected sources

Settings > Profile > **Connected accounts** lists every provider the platform offers, GitHub first, each with a status
(**Not connected** or **Connected as ...**) and a **Connect** or **Disconnect** button. It is independent of how the
person signed in: an email-and-password or Google account connects GitHub the same way a GitHub account does. The
catalog (`shared/source_catalog.py`) says how each one connects: `connect` (a pasted token, GitLab and Bitbucket) or
`oauth` (an OAuth round trip the platform already runs, GitHub: `docs/SIGN_IN_METHODS.md`, "Connecting GitHub to a
signed-in account"). `/capabilities` reports both, and the dashboard branches on that data, never on a provider id.
`GET /api/applications/sources/connections` returns one row per connected provider, each with `applications` (the signed-in user's applications that deploy from it, from `SourceProvider.dependent_applications`) so the disconnect confirmation can name them: each provider's
`SourceProvider.connections(user)` (GitHub reads the account's stored token, the others their `SourceCredential`
rows), limited to the providers `SOURCE_PROVIDERS_ENABLED` offers. The same list opens from the New application wizard
when a provider's repositories cannot be listed.

## What users do

1. Create app, pick GitLab or Bitbucket, choose **Connect**, paste an access token.
2. Launchpad calls the provider with it, refuses it with a specific message when the provider rejects it
   or the scopes are short, and otherwise stores it sealed (AES-256-GCM, the GitHub token scheme and key
   list `GITHUB_TOKEN_ENCRYPTION_KEYS`, a separate AAD per provider). It is never logged or returned.
3. Pick a repository, deploy. **Rotate webhook secret** on the application registers the push (and
   merge/pull request) webhook through the provider's API when the stored token may; otherwise the
   dashboard shows the URL and secret to paste, as it does for GitHub.

Tokens are per user and per host (`SourceCredential`: user, provider, base URL). Reconnecting replaces the
token; disconnecting deletes it. Optional OAuth sign-in for these providers is not part of this.

### GitLab

Personal, project or group access token with `read_api` and `read_repository` (or `api`). Add the
Maintainer role on the project if Launchpad should register the webhook itself. Self-managed: give the
base URL, `https://host[:port]` with no path (a GitLab under a sub-path is not supported).

### Bitbucket Cloud

A repository or workspace access token (Bearer), or an Atlassian API token plus the account email
(Basic, `email:token`). It needs read access to repositories and read/write on webhooks. Atlassian has
retired app passwords, so they are not offered. A repository-scoped token cannot list repositories (the
picker is empty); paste the repository URL instead.

## Design

`api/sources/port.py` is the port; `registry.py` maps each id in `shared/source_catalog.py` to one
implementation (`github.py`, `gitlab.py`, `bitbucket.py`). `Application.source_provider` (default
`github`) picks it. Builders (`api/builds/*`, `aws/codebuild_builder.py`, `aws/platform_builder.py`) and the
deploy path import `fetch_source_tarball` / `resolve_commit_sha` from `api/sources/fetch.py`, which route to
the application's provider; all three builder families (CodeBuild, in-cluster BuildKit, brokered) already
consume one tarball. Webhooks go through `provider.verify_signature` and `provider.parse_delivery`, which
reduce a delivery to pushes and a normalised `PullRequestEvent`; the existing dedup, quota, rollback-pause
and preview logic is unchanged and shared. `api/tests/test_source_provider_ports.py` fails when a provider
branch appears outside `api/sources/` or a builder imports GitHub's fetch directly.

Routes (gateway `/api/...`): `applications/sources/connections`, `applications/sources/<provider>/{repos,repo-info,connection}`,
`webhooks/<provider>/<app id>`. GitHub keeps `applications/github/*` and `webhooks/github/<app id>`.

## Verified against gitlab.com

Run on 2026-12-30 with `GitLabSource` itself (our code and SSRF-safe client, read-only) and a classic
personal access token (`granular: false`, scopes `read_api`, `read_repository`, `read_user`, registry scopes,
with an expiry):

- Token check: `/api/v4/user` then `/api/v4/personal_access_tokens/self` pass; the scope set check reads the
  `scopes` array. `PRIVATE-TOKEN` and `Authorization: Bearer` both work. A bad token gets 401
  `{"message":"401 Unauthorized"}` on every endpoint, mapped to `invalid_token` on connect.
- Project listing (`membership`, `simple`, `search`, `per_page=100`), tree listing, commit lookup by branch
  name and by SHA, and the `repository/archive.tar.gz?sha=` download (200, `application/octet-stream`, one
  top-level directory ending in the SHA) work through the SSRF-safe fetch. A missing project is 404
  `{"message":"404 Project Not Found"}`; a missing ref or an empty project is 404 `404 Tree Not Found`
  (the same body, so the message names both causes).
- Rate limits: `RateLimit-Limit/Remaining/Reset/Name` headers are present (100 per minute burst on a free plan);
  a real 429 was not provoked.

Still mock-only: webhook registration and deletion, merge request notes, `X-Gitlab-Token` deliveries, a
self-managed host, 403 for a short-scope token, 429, and project/group access tokens. The listing is a single
page of up to 100 projects (GitLab's page cap).

## SSRF rules for self-managed GitLab

`api/sources/safe_http.py`: https only; no credentials or path in the base URL; every address the name
resolves to must be public (loopback, private, link-local including 169.254.169.254, shared, reserved and
multicast refused, IPv4-mapped IPv6 unwrapped); the address actually connected to is checked again, so a DNS
answer that changes between lookup and connect is refused; redirects are followed by hand (3 hops), each
hop checked, and `Authorization`/`PRIVATE-TOKEN` are dropped when a redirect leaves the host; connect and read
timeouts on every call; JSON responses capped at 8 MB and archives at `PLATFORM_BUILDER_SOURCE_MAX_BYTES`
(500 MB). The test-only escape hatch is the env var `CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS=1` (and the
`CLOUD_API_ENDPOINT_URL_BITBUCKET_{API,WEB}` overrides); that prefix is already a startup error under
`DEPLOY_ENV=production`. GitHub's own fetch path is untouched.

## What was GitHub-specific (and where it went)

| Was | Now |
|---|---|
| `aws/github_source.py` token read, repo parse, `resolve_commit_sha`, tarball fetch | unchanged, behind `GitHubSource`; builders call `api/sources/fetch.py` |
| `api/services/github_repos.py` repo list, Dockerfile and `EXPOSE` detection | unchanged for GitHub; the Dockerfile and `EXPOSE` rules are reused by the other two (`api/sources/inspection.py`) |
| `application_github_webhook`: `X-Hub-Signature-256`, `push`/`pull_request`, form-encoded bodies | `GitHubSource.verify_signature/parse_delivery`; one generic handler for every provider |
| `parse_pull_request_event`, `targets_connected_repo`, PR URL `github.com/.../pull/N` | provider builds a `PullRequestEvent`; repo match and PR URL come from the provider |
| PR preview comment (`api/services/pr_preview_comment.py`) | posted through `SourceProvider.comment_on_pull_request` for all three providers (GitHub issue comment, GitLab MR note, Bitbucket PR comment); skipped when the token cannot write |
| `ApplicationCreateSerializer` GitHub URL check | asked of the provider (`owns_url`, `url_hint`) |
| GitHub OAuth token in `users.metadata` | unchanged; non-GitHub tokens are `SourceCredential` rows |

The webhook secret is still stored in `Application.github_webhook_secret` (the column name predates the
port). A registered hook's id is `Application.metadata["source_webhook_id"]` and is deleted on rotate and on
application delete.

## Provider docs the implementation follows

- GitLab webhooks: https://docs.gitlab.com/user/project/integrations/webhooks/ (secret token arrives
  as `X-Gitlab-Token`, compared here with `hmac.compare_digest`; the newer signing token,
  `webhook-signature`, is not used because the project webhook API this uses sets the secret token),
  events and payloads https://docs.gitlab.com/user/project/integrations/webhook_events/ (`Push Hook`,
  `Merge Request Hook`, `object_attributes.{iid,action,state,source_branch,target_branch,last_commit.id,source_project_id,target_project_id}`),
  hooks API https://docs.gitlab.com/api/project_webhooks/ (`POST /projects/:id/hooks` with `url`, `token`,
  `push_events`, `merge_requests_events`, `enable_ssl_verification`; `DELETE /projects/:id/hooks/:hook_id`).
  REST: `/user`, `/personal_access_tokens/self`, `/projects`, `/projects/:id/repository/{tree,files/:path/raw,commits/:ref,archive.tar.gz}`.
- Bitbucket Cloud payload shapes were checked on 2026-12-30 against
  https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/ (fixtures in
  `api/tests/fixtures/bitbucket/`, which lists what is documented and what is guessed). One mismatch fixed:
  `pullrequest:updated` fires for any pull request edit, so an update whose head commit the preview already
  built no longer rebuilds it. `diagnostics:ping` is not on those pages (guessed).
- Bitbucket Cloud webhooks: https://support.atlassian.com/bitbucket-cloud/docs/manage-webhooks/ (secret:
  `X-Hub-Signature: sha256=<HMAC-SHA256 hex of the raw body>`, compared in constant time). Event keys
  and payloads: https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/ (`X-Event-Key`
  `repo:push`, `pullrequest:created|updated|fulfilled|rejected`, `diagnostics:ping`). REST 2.0 from
  https://api.bitbucket.org/swagger.json: `/user`, `/repositories`, `/repositories/{ws}/{repo}`,
  `/refs/branches/{name}`, `/src/{ref}/{path}`, `/hooks`.

## Unverified, check on the first real run

- No call has reached gitlab.com, a self-managed GitLab or bitbucket.org. Fake servers cannot prove the
  providers' behaviour, only that Launchpad sends and reads what the docs say.
- The event-payloads page of Bitbucket did not render for automated fetch, so the `repo:push` and
  `pullrequest:*` shapes follow the documented payload structure as published in Atlassian's references,
  not a captured delivery.
- Bitbucket archive download is `https://bitbucket.org/{ws}/{repo}/get/{sha}.tar.gz` with the token in the
  `Authorization` header. Whether every token type is accepted there (versus the API host only) is not confirmed.
- Bitbucket API-token scope names shown in the dialog (`read:repository:bitbucket`, `read:webhook:bitbucket`,
  `write:webhook:bitbucket`) are from memory of Atlassian's scoped tokens; confirm them against the token UI.
- Bitbucket PR payloads carry a 12-character head hash; Launchpad resolves the full SHA through the branch
  API before building a preview, so a force-push between the two calls builds the newer commit.
- Bitbucket `pullrequest:updated` also fires for title edits; each one redeploys that preview.
- GitLab `update` merge request actions only build when `oldrev` is present (new commits).
- A GitLab behind a sub-path (`https://host/gitlab`) is rejected, not supported.

## Connecting by signing in

When `GITLAB_SIGNIN_ENABLED` / `BITBUCKET_SIGNIN_ENABLED` are on (auth-service and infrastructure-service), Settings >
Connected sources offers **Connect GitLab** (and Bitbucket) as an OAuth round trip, with **Use a token for GitLab** beside it
for the pasted-token path above; signing in with the provider creates the same connection. Both land in `SourceCredential`
(`token_kind` `pasted` or `oauth`). OAuth tokens expire after about two hours and are refreshed on use through auth-service;
when the provider refuses the refresh token the connection shows **Reconnect needed**. GitLab requests then send
`Authorization: Bearer` for both kinds of token (GitLab accepts personal access tokens that way). Details, redirect URIs and
scopes: `docs/SIGN_IN_METHODS.md`.
