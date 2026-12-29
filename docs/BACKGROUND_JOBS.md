# Background workers and cron jobs

An application has a **kind**: `web` (a port, a URL and a health check; everything before this feature),
`worker` (a long-running process with no port or URL, restarted if it dies) or `cron` (a process started
on a schedule). A worker or cron app builds from the same repository, image and environment variables as a
web app, runs in the infrastructure's own network (no second VPC), and appears in the same logs panel.

Behind `BACKGROUND_JOBS_ENABLED` (same value in application-service and infrastructure-service). Off is the
one-line rollback: no new worker or cron app can be created, `/capabilities` reports `app_kinds: ["web"]`
everywhere, and a deploy of an existing worker or cron app fails with "not enabled on this deployment".
Web apps are unaffected either way. Mock-verified and kind-lane-free: never run on a real account.

## What each target does

| Target | Worker | Cron | Time limit | Retries | Overlap policy | Run history |
|---|---|---|---|---|---|---|
| AWS ECS Fargate | ECS service, no load balancer, no port | EventBridge Scheduler schedule runs the app's task (`RunTask`) | not enforced | launch retries only | not enforced | last tasks of the app's task family (ECS keeps stopped tasks about an hour) |
| AWS EKS, your Kubernetes cluster | Deployment, no Service or Ingress | CronJob | `activeDeadlineSeconds` | `backoffLimit` | `concurrencyPolicy` | Jobs in the namespace |
| AWS EC2 (Docker host) | container with `--restart unless-stopped` | systemd timer + one-shot unit running `docker run --rm` | `timeout` | loop around the run | `flock` (forbid) or replace | last run, from systemd |
| Cloud Run, Container Apps, GKE, AKS, GCE, Azure VM | "Not available on this target yet" | same | | | | |

"Not enforced" is shown in the UI. On ECS the platform does not kill a run that exceeds its time limit,
retry after a non-zero exit, or stop an overlapping run: EventBridge Scheduler only retries a failed launch.

Demo infrastructures record the app and report plausible scheduled runs without any cloud.

## Start command and schedule

`start_command` replaces the image's default command (Docker `CMD`; the entrypoint stays). It was an unused
column before; web apps ignore it.

`schedule` is a standard 5-field cron expression (`*`, lists, ranges, steps, month and weekday names).
Restrict either the day of the month or the day of the week, not both (EventBridge cannot express both).
`timezone` is an IANA name, default `UTC`; a local time a daylight-saving jump skips does not fire that day.
`concurrency_policy` is `forbid` (default) or `replace`, `timeout_seconds` 60 to 86400 (default 3600),
`retries` 0 to 5 (default 0). `POST /api/applications/cron-preview {schedule, timezone}` validates an
expression and returns the plain-language description and the next three runs; the create form uses it.

Edits (`PATCH .../update`) apply at the next deploy, like every other setting.

## Resource names and delete

One exact name per cron app, `lp-cron-<slug>-<hash of infrastructure and app id>`, is the schedule, its
schedule group and the IAM role the schedule runs as (an inline policy that can only `ecs:RunTask` that
app's task-definition family and pass the task execution role). They are recorded in
`Application.job_state["refs"]` and passed to the cleanup job, so delete, retry and Delete everything
remove them by name, stop running tasks, deregister the task definitions and delete the log group.
Kubernetes workloads are in `runtime_refs` and removed by the same teardown as web apps (`cronjob` is a
delete kind). EC2 units live on the app's own instance and go with it; a redeploy rewrites them in place.

Sleep: ECS worker scales to zero; ECS cron disables the schedule; Kubernetes worker scales to zero;
Kubernetes cron deletes the CronJob and wake applies it again (the bring-your-own ServiceAccount may create
and delete CronJobs but not patch them); EC2 stops the instance, which also pauses the timer.

## IAM

Cron on AWS needs **policy v18**: `scheduler:*Schedule`, `*ScheduleGroup` and tagging on schedule and
schedule-group resources. `ecs:RunTask` and `iam:PassRole` were already covered by `ecs:*` and `iam:*`. An
infrastructure still on v17 fails the cron deploy with an access-denied error, and the dashboard's
*Refresh policy* flow fixes it. Workers need no new grant. The bring-your-own role already grants CronJob
create, get, list and delete.

## Alerts

Failed cron runs raise `cron_failed` through the same path and dedupe as the other app alerts
(`docs/APP_HEALTH_AND_ALERTS.md`): 15-minute cooldown per app, 6 emails per user per hour. A worker with no
process raises `app_unhealthy` after 10 minutes and `app_recovered` when it runs again. The health monitor
cycle runs both checks. A run Launchpad cannot read (ECS keeps stopped tasks about an hour, a monitor
cycle is 5 minutes) can be missed if the monitor was down for longer.
