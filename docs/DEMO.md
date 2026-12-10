# Ten-minute demo

A click path for showing Launchpad on the demo profile (`DEPLOY_ENV=demo`), what to say at each
step, what is real and what is simulated, and what to do when something breaks.

## Before the demo (15 minutes, the night before or the morning of)

On the host (`/opt/launchpad`, see `deploy/ec2/RUNBOOK.md` §4d):

```bash
sudo LAUNCHPAD_TEST_HOST=1 ./set-demo-mode.sh      # once; skip if the host is already on demo
sudo LAUNCHPAD_TEST_HOST=1 ./deploy.sh <release sha>
sudo ./doctor.sh                                   # every line OK (swap/backup WARNs are fine)
sudo demo/seed-demo.sh                             # "seed OK"; re-run any time, it only tops up
sudo cat /root/launchpad-demo-signin.txt           # the sign-in link for the demo owner
```

**Build budget.** Every deploy counts toward `PLATFORM_BUILD_MAX_PER_USER_PER_HOUR` (default 20)
for the demo owner, simulated or not. A fresh seed spends about 5 builds. Do not purge and re-seed
repeatedly in the hour before the demo, or the live *Deploy* fails with "Build rate limit exceeded".
If you must rehearse a lot on the demo host, set a higher value in `env/application.env` and redeploy
(and remove it when flipping back to production).

Then, in the browser you will present from:

1. Open the sign-in link once. It lands on the dashboard as Maya (Acme Robotics). Close the tab;
   the session stays. Re-run `seed-demo.sh` for a fresh link if you sign out.
2. Open the dashboard (`/dashboard`) and the seeded `storefront` app page
   (Applications → storefront) in the signed-in window.
3. Open the landing page (`/`) and `/security` in a **private window**: a signed-in browser is
   sent from `/` straight to the dashboard.
4. Have a terminal open with `bash` and `curl` (any laptop) to run an onboarding command. In demo
   mode the script makes no cloud calls; it only needs to reach the site to call back.
5. Leave the demo banner visible; it is the honest label for what follows.

## The click path

| Min | Where | Do | Say |
|---|---|---|---|
| 0:00 | `/` (private window) | Scroll the hero and the three steps | "Launchpad deploys your apps into **your own** cloud account. We never host them; you keep the account, the resources and the bill." |
| 1:00 | `/security` (private window) | Show the permissions summary and the trust policy | "This is everything the role in your account can do, and the one principal that can assume it. No surprises." |
| 1:30 | Dashboard | Overview: three infrastructures (AWS, GCP, Azure), apps, recent deploys | "Acme's demo org has one infrastructure per cloud; AWS is the real one. One dashboard, one deploy flow." |
| 2:00 | Infrastructure → **New infrastructure** | Pick **GCP** (note the *Preview* chip), then **Kubernetes** (GKE Autopilot) vs **Containers** (Cloud Run), region `europe-west1`, Create | "Pick your cloud, pick Kubernetes or serverless containers, pick a region." |
| 3:00 | The new infrastructure's page | Show the onboarding command, copy it, paste it in the terminal and run it | "You run one script in your own cloud shell. It creates a service account in your project and calls us back. We hold no key for your project; in Preview that also means we cannot act in it yet." |
| 4:00 | Same page, then **View infrastructure** | The page says "project connected"; the infrastructure page is Active within seconds. Open *Provisioning logs* (network, cluster, load balancer IP, registry) | "Launchpad now builds the network, the cluster and the registry in your project." |
| 5:00 | Seeded `acme-prod-us` (AWS) → **New database** | Name it, keep the defaults (PostgreSQL, smallest class), Create. It is Active in a few seconds on demo; reload if the card still says Pending. The same dialog on a GCP or Azure infrastructure offers that cloud's services (Cloud SQL, Azure Database, ...) | "Managed databases in your account, private subnets, credentials in your own secrets manager." |
| 6:00 | Applications → `storefront` | Deployment history, then **Redeploy**: Deploying → Active in a few seconds on demo | "Push to GitHub, or press Deploy. We build the image and roll it out in your account." |
| 6:30 | Same page | **Build logs** on the newest history row; then *Live logs* → **Load logs** → **Live** (new lines every couple of seconds) | "Build and runtime logs, live." If asked about the `DATABASE_URL` line: "That is the demo app's own output. Launchpad shows your app's logs as written, to owners, admins and developers only, and stores none of it." |
| 7:30 | Same page | Open the URL row; metrics panel ("Sample data" on demo) | "Every app on AWS gets a URL; metrics come from your cloud's monitoring." |
| 8:00 | Same page | Deployment history → an earlier deploy → **Roll back**: the preview shows image, resources and env changes → **Confirm rollback**. Auto-deploy pauses until you resume it | "Rollback shows exactly what changes before it happens." |
| 9:00 | Settings → Organization | Members and roles, security contact | "Owner, admin, developer, viewer. Viewers can't see secrets or deploy." |
| 9:30 | — | Wrap up with the *real vs simulated* line below | |

If an app on GCP or Azure is part of the story, use the seeded `recommendations` (GCP) or
`fleet-telemetry` (Azure) apps the same way as `storefront`.

## What is real, what is simulated

Say this plainly when asked, and at the end:

| Part | On this demo | In production |
|---|---|---|
| Sign-in, organizations, roles, permissions | Real code paths | Same |
| Onboarding command, single-use token, callback | Real; the script runs in mock mode and skips every cloud call | Creates the role / service account / service principal in the customer's account |
| Provisioning, builds, deploys, logs, metrics, costs, rollback | Simulated with provider-specific names and URLs | Real cloud calls on AWS; GCP and Azure are refused |
| AWS | Verified on a real AWS account (one recorded run) | GA |
| GCP and Azure | **Preview: mock-verified only, no real-cloud run yet** | Preview |

One sentence: *"What you saw is the real product with the cloud calls simulated. AWS has run
end to end on a real account. GCP and Azure are in preview and have not run against a real
project or subscription yet."* Never claim GCP or Azure have been verified on a real account.

## If something breaks

| Symptom | Fallback | Fix afterwards |
|---|---|---|
| Signed out, or the link says sign-in failed | Re-run `sudo demo/seed-demo.sh`, open the new link | Refresh tokens rotate; each link is good for one browser session |
| The new infrastructure stays in *Provisioning* | Switch to the seeded infrastructure for the same cloud (already Active) | `sudo ./doctor.sh`; `. ./lib.sh; $C logs infrastructure-worker` |
| The onboarding command fails in the terminal | Show the seeded, already-connected infrastructure and explain what the script did | Check the callback URL in the command matches the site |
| A deploy fails with "Build rate limit exceeded" | Show the seeded history and build logs; do not retry live | The demo owner used up the hourly build budget; see *Build budget* above |
| A deploy hangs in *Building* | Show the seeded app's history and a completed build log | `. ./lib.sh; $C logs application-worker` |
| Runtime logs do not stream | Reload the page; show a completed deployment's build log instead | Cloudflare closes idle streams after 100 s; the server heartbeat should prevent it |
| The whole site is down | Show the landing page from a local `pnpm dev` or the recorded walkthrough | `sudo ./smoke.sh`, `sudo ./doctor.sh`; `deploy.sh <sha>` rolls back automatically on a failed release |

## After the demo

```bash
sudo demo/seed-demo.sh --purge     # removes the seeded infrastructures and apps
sudo ./set-real-mode.sh            # only if the host goes back to production
sudo ./deploy.sh <release sha>
```
