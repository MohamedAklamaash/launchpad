# Application health, metrics and email alerts

All reads go to the customer's own cloud account through the same keyless session as runtime logs
(`docs/RUNTIME_LOGS.md`). Metrics are read live and never stored by Launchpad.

## Metrics panel

`GET /api/applications/{id}/metrics?range=1h|6h|24h|7d` (owner, admin, developer). Series that a target
cannot produce come back in `unavailable` with a reason code; the UI shows the reason, never a number.

| Target | Series | Not available |
|---|---|---|
| AWS ECS Fargate | CPU, memory (`AWS/ECS`), requests, latency, 4xx/5xx, healthy targets (`AWS/ApplicationELB`) | none |
| AWS EKS | CPU, memory (Container Insights), same load balancer series | Container Insights pending until the add-on reports |
| AWS EC2 (Docker host) | CPU, network in/out (`AWS/EC2`, `InstanceId`) | memory (needs the CloudWatch agent), request series (no load balancer) |
| Cloud Run, Container Apps | requests | everything else: "not available yet for this provider" |
| BYO Kubernetes | CPU, memory from metrics-server | request series |
| Demo infrastructures | generated values, labelled **Simulated** | memory and load balancer series on VM targets |

No IAM change: `cloudwatch:GetMetricData` has been in `LaunchpadDeploymentPolicy` since v5 (it takes no
resource). `ListMetrics` is not used. A connection that lost it gets a 422 and the dashboard's
*Refresh policy* dialog.

## Health state

`health_state` is on the application list and detail responses: `healthy`, `degraded`, `unhealthy`,
`sleeping`, `deploying`, `not_deployed`. `api/services/app_health.py` derives it:

- `is_sleeping` is Sleeping; BUILDING, PUSHING_IMAGE and DEPLOYING are Deploying; FAILED is Unhealthy
  ("The last deploy failed"); CREATED is Not deployed.
- A running (ACTIVE) app takes the last probe result. The probe reads the load balancer's
  `HealthyHostCount` (the lowest of the last three minutes) and `HTTPCode_Target_5XX_Count` /
  `RequestCount` over the last 10 minutes: no healthy target is Unhealthy; fewer than the desired count,
  or at least half of 20+ requests failing, is Degraded.
- Targets without a load balancer (EC2, Cloud Run, Container Apps, BYO) report no health signal, so a
  running app there is Healthy by deploy status only and never raises an unhealthy alert.
- The list endpoints never call the cloud: they read the stored probe result.

The dashboard shows the health badge beside the status badge only for running apps; the status badge
already says Sleeping, Deploying and Failed.

## Probe and alerts

The deployment worker runs one probe loop (`APP_HEALTH_POLL_SECONDS`, default 300, `0` disables;
a Redis lock keeps two workers from probing at once). It probes ACTIVE, awake apps on real (non-demo)
infrastructures, whether or not their alerts are on (the toggle only controls email). Each probe is one `GetMetricData` call in the customer's account,
about 8 metrics per app per probe (roughly $0.7 per app per month in CloudWatch API charges).

Emails go through the existing notification queue and `infra-notification-event` template with three new
events:

| Event | When |
|---|---|
| `deploy_failure` | a deploy or rollback fails (the sanitized error only) |
| `app_unhealthy` | the app has been Unhealthy for 10 minutes (two probes) |
| `app_recovered` | an app that had an `app_unhealthy` email is no longer Unhealthy |
| `cron_failed` | a cron app's scheduled run failed (15-minute cooldown; `docs/BACKGROUND_JOBS.md`) |

Worker apps (no URL, no load balancer) are not probed through `GetMetricData`: the same cycle asks the
target whether the worker has a running process and raises `app_unhealthy` / `app_recovered` from that.

Recipients are organization owners and admins (with organizations off: the application's owner).
Dedupe: per application and event, one email per cooldown (15 minutes for deploy failures, 1 hour for
the other two), at most 6 alert emails per user per hour, and a recovery email only after an unhealthy
one. Turn alerts off per application with `PATCH /api/applications/{id}/update {"alerts_enabled": false}`
or the toggle in the application's Observability section.
