# Pull request previews

Off by default and unproven on a real cloud account (run only against mocks and the test suites).
Each preview is a real deployment in the customer's own cloud account and is billed there, so every
limit below exists to bound that bill.

## Turning it on

1. Operator: `PREVIEW_DEPLOYMENTS_ENABLED=true` in both `infrastructure.env` and `application.env`
   (`check-env.sh` requires the same value in both and warns when it is on). The flag is reported in
   `GET /api/infrastructures/capabilities` as `preview_deployments`; the dashboard shows the panel only then.
2. Owner, per application: *Turn on previews* in the application's *Pull request previews* panel
   (`preview_deployments` on `PATCH /api/applications/<id>/update`).
3. Owner: add the **Pull requests** event to the application's GitHub webhook (the same URL and secret
   as auto-deploy). Without it GitHub never tells Launchpad about a pull request.

## What a pull request does

The existing webhook, `POST /api/webhooks/github/<app id>`, verifies `X-Hub-Signature-256` and then
handles `pull_request` beside `push`:

| Action | Result |
|---|---|
| `opened`, `reopened`, `synchronize` | Create or redeploy the preview of that PR. |
| `closed` (merged or not) | Delete the preview and queue removal of everything it created. Works even if previews were switched off afterwards. |
| anything else | Ignored. |

A preview is a child `Application` row (`PullRequestPreview` links it to the parent and the PR) in the
parent's infrastructure, so it uses the same runtime path as the parent (ECS Fargate, EKS, EC2, BYO
through `api/runtimes/registry.py`), the same VPC and the same registry, and gets its own URL from its
own name, `<parent>-pr-<number>`. Nothing in the preview code names a provider.

Ignored, with the reason returned to GitHub: previews off (platform or application), a fork or a
deleted fork (head repository differs from the base repository by name or id), a base repository that
is not the connected one, a base branch other than the application's tracked branch, a head that is not
a 40-character SHA and a plain branch name, a preview of a preview, an exited infrastructure, and a name
that another application already uses.

## Cost controls

- **Cap**: at most `preview_max_concurrent` (default 3, ceiling `PREVIEW_DEPLOYMENTS_MAX_CEILING`=10)
  previews per application. The cap is checked before any quota is charged.
- **Size**: the smallest: 0.25 vCPU / 0.5 GB on managed compute, the catalog's first machine size on VM targets.
- **TTL**: `PREVIEW_DEPLOYMENTS_TTL_HOURS` (72) after the last push. The worker's preview reaper runs every
  `PREVIEW_REAP_INTERVAL_SECONDS` (300) and removes expired previews, every preview of an application that
  turned previews off, and every preview if the platform flag is switched off. It runs regardless of the flag.
- **Rate limit**: every create or redeploy charges `PREVIEW_DEPLOYS_PER_APP_PER_HOUR` (10, per parent) first,
  then the organization build and deploy quotas in `deploy_quota.py`. A preview storm gets a 429 with
  `Retry-After`, builds nothing and costs nothing.
- **Queued jobs re-check**: a deploy job that was queued before previews were switched off is dropped.

## What a preview gets

- Environment variables: the parent's, re-read at the start of every preview deploy, minus anything that looks
  like a database connection (key names such as `DATABASE_URL`, `POSTGRES_*`, `REDIS_*`, or values starting with
  `postgres://`, `mysql://`, `mongodb://`, `redis://` and similar). The dropped names are listed on the preview.
  Values the owner stored in plain environment variables are copied (encrypted at rest like the parent's);
  Launchpad has no secret store of its own, and database credentials stay references to Secrets Manager.
- No database. The owner can attach non-production ones with `preview_database_ids` on the update endpoint
  (checked like `attached_database_ids`); there is no dashboard control for it yet.
- A comment with the preview URL on the pull request, posted once after the first successful deploy with
  the token the application's owner already connected, through the source provider
  (`SourceProvider.comment_on_pull_request`: a GitHub issue comment, a GitLab merge request note, a
  Bitbucket pull request comment). No token, a token that cannot write (GitLab needs the `api` scope,
  Bitbucket write access to pull requests), a provider error or a demo infrastructure only skips the
  comment; it never fails or retries the deploy.

## Teardown

Deleting a preview (PR close, the *Delete preview* button, the reaper, deleting or nuking the parent)
goes through `ApplicationService.teardown_application`: the row is deleted and the usual cleanup job is queued
with the runtime refs (ECS service, listener rules, target group, task definition, or the runtime's own
cleanup hook). Previews add two exact-name deletions to that job, `api/services/pr_preview_leftovers.py`: the
preview's own CloudWatch log group and its own image tags in the shared registry (never a prefix match; tags
also used by another application are kept). They run after the compute is deleted and are best effort: a failure there is logged and never retries the job that removes the service. Deleting the parent removes its previews first; the foreign key
is `PROTECT` so a parent can never be dropped with live previews. *Delete everything* iterates every
application row, previews first, and the registry and log groups go with the infrastructure.

If a deploy of the preview is running when it is closed, the preview is marked expired and the reaper
removes it on its next pass.

## Not done

- Not run on any real cloud account. The comment has only been exercised against mocked HTTP (GitHub) and fake servers speaking the GitLab and Bitbucket REST shapes.
- No dashboard control for the preview database list.
- A deleted preview whose pull request is still open comes back on the next push (it counts against the quota again).
