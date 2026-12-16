# UX audit: from sign-in to the first live URL

The guided flows a brand-new user walks: the dashboard home, the new-infrastructure wizard,
the "waiting for connection" and provisioning screens, the new-application wizard, the deploy
progress, the database dialog, and every empty, error and success state in between. Written by
lp-ux-flows on 2026-12-16 against `main` at `51bbc21` (after #383). lp-porter-ui owns the design
system, shell, lists and detail pages; the findings below stop at the flow boundaries.

## How this was done, and what each finding is based on

Every finding carries a provenance tag, because they were not all observed the same way:

| Tag | Meaning |
|---|---|
| `code` | Read in the component source. Deterministic: the behaviour is what the code says. |
| `fixture` | Seen in a browser against the UI review fixture gateway (`launchpad-frontend/scripts/ui-review/`), which renders every state with canned data but changes no state on mutations. Screenshots under `docs/ux-audit/`. |
| `demo-stack` | Needs a demo-mode stack (`e2e/stack/run-remote.sh`) to observe: timing of the connect → provisioning → Active transition, the simulated build, toasts after real mutations. **Not yet observed in this audit**: the test host had 1.9 to 4 GB free during the audit, below the 6 GB floor the stack refuses to start under, and the only other stack on it belonged to another worker. These items are listed in *Pending a demo-stack run* and are re-checked when the e2e lane runs for the fix PRs. |

The fixture run happened on the laptop, not the test host, for the same disk reason (one
production build and a headless Chromium, nothing else). Nothing here was observed on a real
cloud account; the real-run plan is `docs/REAL_RUN.md`.

Baseline step counts come from the UI code and from the click sequences the Playwright suite
encodes (`e2e/tests/wizard.spec.ts`, `deploy.spec.ts`, `databases.spec.ts`), so they are exact
for the "before" state and reproducible for the "after".

## The journey, as a new user sees it today

Signed in with GitHub, no organization data, no infrastructure.

| # | Screen | What the user has to do | Clicks | Typed fields | Leaves the tab |
|---|---|---|---|---|---|
| 1 | `/dashboard` empty state | Read "Connect your first cloud account", click **Add infrastructure** | 1 | 0 | |
| 2 | Wizard: Provider | AWS is preselected. Click **Next** | 1 | 0 | |
| 3 | Wizard: Account | Type a name and the 12-digit account id. Click **Next** | 1 | 2 | Yes: find the account id in the AWS console |
| 4 | Wizard: Compute | ECS Fargate preselected; "Max CPU 4 / Max memory 8" prefilled. Click **Next** | 1 | 0 | |
| 5 | Wizard: Region | Open the dropdown, search, pick, click **Create infrastructure** | 3 | 1 | |
| 6 | Connect your AWS account | Read the token warning, click copy, open CloudShell, paste, run, wait for "connected", click **View infrastructure** | 2 | 0 | Yes: AWS CloudShell (1–2 min) |
| 7 | Infrastructure page, Provisioning | Wait 5–10 min (15–20 on EKS). Logs are collapsed. No elapsed time. Nothing says it is safe to leave | 0–1 | 0 | |
| 8 | Infrastructure page, Active | Find **Deploy** / **New application** | 1 | 0 | |
| 9 | App wizard: General | Pick the infrastructure (unless `?infra=` was carried), type a name. **Next** | 2–3 | 1 | |
| 10 | App wizard: Repository | Paste the GitHub URL. Branch and Dockerfile prefilled. **Next** | 1 | 1 | Yes: GitHub, to copy the URL |
| 11 | App wizard: Resources | Port 8080, 0.25 vCPU / 0.5 GB prefilled. **Next** | 1 | 0–1 | |
| 12 | App wizard: Environment | Optional variables. **Deploy application** | 1 | 0 | |
| 13 | App page, Building → Live | Watch the timeline. Build logs appear only while building. URL row appears when Active; open it | 1 | 0 | |

**Baseline: 17–19 clicks, 5–6 typed fields, 3 tab switches, 2 screens where the user waits
with no estimate of how long** (steps 6 and 7; step 13 has a timeline with hints but no elapsed
time either). Time-to-first-deploy on a demo stack: pending (see *Measuring*).

## Findings

Severity: **S1** a dead end or a wrong signal; **S2** a moment of confusion or an avoidable step;
**S3** polish. Each row names the fix PR it belongs to (see *Fix plan*).

### A. Dashboard home (`/dashboard`)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| A1 | S1 | `code` | The home page decides whether to greet you as new by **account age** (`isNewAccount`, 60 minutes), not by where you are in the journey. A user who signed in yesterday and never connected an account gets "Welcome back" and the same stats grid as a seasoned org. Nothing on the page says what the single next action is. | A first-run checklist, driven by state: connect an account → run the setup command → provisioning → deploy your first app → open the URL / add the webhook. One highlighted next action; the rest greyed. Hidden once every step is done. | 1 |
| A2 | S2 | `code` | With one infrastructure in PENDING (setup command not run yet), the page shows a stats grid "Infrastructures 1 · Active 0 · Running apps 0 · Compute limit 4 vCPU" and a *Needs attention* row "Waiting for the onboarding script". The stats are noise at this stage and "Compute limit … vCPU" is jargon nobody set knowingly. | Stats grid only once something is Active; "Compute limit" renamed and explained, or dropped from the home page. | 1 |
| A3 | S2 | `code` | Header primary action is always **Add infrastructure**. Once the first infrastructure is Active and has no apps, the obvious next action is **Deploy**, which is the secondary (outline) button. | Primary action follows the checklist: Deploy when an Active infrastructure has no apps. | 1 |
| A4 | S2 | `code` | "Quick actions" lists four links including "Read the quickstart" and "Invite teammates" before the user has anything running. The panel competes with the empty state for attention. | Fold into the checklist; keep quick actions for established orgs only. | 1 |
| A5 | S3 | `fixture` | Empty-state copy "Launchpad builds the network, registry and cluster inside your own account on AWS, Google Cloud, Azure, Your Kubernetes cluster" reads the registry labels as a sentence and trips on the last one. | Use `accountNoun`s with an Oxford "or"; cap the list at the GA providers plus "and more in Preview". | 1 |

### B. New infrastructure wizard (`/dashboard/infrastructures/new`)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| B1 | S1 | `code` | The initial compute type is the literal `'ecs_fargate'` in `page.tsx`, not the registry's `default_compute`. It happens to match AWS today, but it is a provider branch in a page component (the owner's registry rule), and it is why the first provider step never shows which compute is recommended. | Initial state from `providers[0].defaultCompute` / `ComputeDescriptor.recommended`. | 2 |
| B2 | S1 | `code` | **Region is the last step**, after compute, although it is the one choice that cannot be changed, drives price and is where SCP denials and quota problems live (`docs/REAL_RUN.md` §0.5). The user commits to a compute type and limits before being asked where. | Region moves into the Account step (one screen: name, account id, region), with the hint "Can't be changed later. If your organization restricts regions, pick one it allows; the setup command checks it before changing anything." | 2 |
| B3 | S2 | `code`/`fixture` | Compute cards show the kind ("Containers") and a product name ("ECS Fargate") with a terse blurb ("Serverless containers on ECS"). No "Recommended" mark; nothing explains *why* one would pick Kubernetes. The EKS card does not say it takes 15–20 minutes and costs a control plane. | `ChoiceCard` with `recommended` and the one-line `blurb` and `costHint` from the registry (added in lp-porter-ui-3). Provision time on the card. | 2 |
| B4 | S2 | `code` | "Max CPU (vCPU) 4" and "Max memory (GB) 8" sit on the compute step as required fields with no explanation. They are ceilings shared by every app on the infrastructure; a new user cannot tell whether 4 is small or large, or that they can be changed later in Settings. | Move them behind an "Advanced: resource ceilings" disclosure with one sentence; keep the defaults. | 2 |
| B5 | S2 | `code` | **No cost line before Create.** The summary rail says "Everything is created in your AWS account and billed by AWS", which is true and unhelpful: the user is about to create a NAT gateway and a load balancer that bill around $2.60 a day idle (`docs/REAL_RUN.md` §2). | Show `costHint` from the registry in the summary and on the last step, with the date of the list price and a link to the cost table. Preview targets, which have no figure, show nothing. | 2 |
| B6 | S2 | `code` | The summary rail (the only place with the provision estimate and the "what happens next" copy) is `hidden lg:block`. On a laptop narrower than 1024 px, and on every phone, the user never sees it. | A compact "What happens next" line under the last step at every width; the rail stays at `lg+`. | 2 |
| B7 | S2 | `code` | Account id field: the error appears only after the pattern fails (`codeInvalid`), with the right text, but there is no hint on where to find the id. The step blurb says "enter the AWS account ID of the AWS account it will live in". | Hint: "Top-right account menu in the AWS console, or `aws sts get-caller-identity`"; from the adapter (`idWhere`). | 2 |
| B8 | S3 | `code` | Step blurb on Compute: "Choose serverless containers, a Kubernetes cluster or one Docker host VM, then set CPU and memory ceilings. This can't be changed later." Two unrelated sentences; the second one reads as if the ceilings cannot be changed either (they can). | Split: "Can't be changed later" belongs to the compute cards only. | 2 |
| B9 | S3 | `code` | Provider cards for Preview providers say "Preview" with a `title` tooltip explaining it; on touch there is no tooltip. | One visible line under the card: "Preview: simulated on this deployment, not yet run on a real account." (copy from the adapter). | 2 |

### C. Connect your account (after Create)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| C1 | S1 | `code` | `useConnectedPoll` polls every 5 s **forever** and has no notion of elapsed time. If the script fails in CloudShell (wrong account, SCP denial, expired token), the page keeps saying "Waiting for the script to connect … This page updates on its own" indefinitely. There is no "it has been 10 minutes, here is what to check" state and no retry path on the page. | A `CommandBlock` status strip: waiting (with elapsed), then after 5 minutes a timeout state with "Show the command again", "What the script checks" (preflight FAIL lines) and a link to the troubleshooting doc. A "The script said it failed?" expander with the three most common causes. | 3 |
| C2 | S1 | `code` | The poll treats **any status other than PENDING as connected** (`i.is_cloud_authenticated \|\| i.status !== 'PENDING'`). An infrastructure that moves to ERROR or DESTROYED without ever authenticating would show the green "AWS account connected" banner. | Connected means `is_cloud_authenticated`; a non-PENDING status without it is its own failed state. | 3 |
| C3 | S2 | `code` | The page leads with a yellow "This token is shown once" warning *above* the command, then the command, then a second CTA "Track provisioning" under it. First read is "something is wrong" before "here is what to do". | Order: the command block first, with copy; the token note as one quiet line under it; one CTA. | 3 |
| C4 | S2 | `code` | Copy affordance is a bare icon in the corner of the command card (`aria-label="Copy command"`), easy to miss; the `<pre>` scrolls horizontally with the long single line, so on a phone the user cannot see the whole thing. | `CommandBlock` (copy button with a label, wrapped text). | 3 |
| C5 | S2 | `code` | Description: "Run this command in a shell with AWS credentials for account 1234… AWS CloudShell already has the tools it needs." A first-time AWS user does not know where CloudShell is. | One sentence with a link: "Open AWS CloudShell (the terminal icon in the console's top bar), paste, press Enter." (`cloudShellUrl` on the adapter). | 3 |
| C6 | S3 | `code` | After "connected" the banner says "Provisioning has started. It takes about 5-10 minutes on Fargate and 15-20 on EKS." regardless of which compute was picked. | Use `provisionMinutes` for the chosen compute. | 3 |

### D. Provisioning (infrastructure page while PROVISIONING)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| D1 | S1 | `code` | No elapsed time anywhere, and the estimate lives in a banner sentence. The user cannot tell whether 7 minutes is normal or stuck. | `ProgressSteps` with `startedAt` (environment `updated_at` when provisioning began) and `etaMinutes` from the registry. | 4 |
| D2 | S1 | `code` | **Nothing says it is safe to leave.** A notification email is in fact sent on success and on failure (`run_worker.py` → `NotificationService.send_provision_success/failure`), but the page never mentions it. | Note under the progress: "Safe to leave this page. We email you at … when it is ready or if it fails." (email from the auth store). | 4 |
| D3 | S2 | `code` | Provisioning logs are **collapsed by default** and only start polling once expanded; the banner says "The provisioning logs below show live progress". | Open by default while in flight; collapsed once Active. | 4 |
| D4 | S2 | `code` | The 4-step timeline ("Created / AWS account connected / Provisioned / Ready") has no detail line while running; the status banner repeats what the timeline shows. | One progress component with the current stage's detail, replacing the banner while in flight. | 4 |
| D5 | S2 | `code` | On ERROR the banner says "Provisioning failed. Use **Reprovision** to retry." The Reprovision button is in the header, above, not next to the sentence. The failure hint (reason + next step) is shown when the backend has one, which is good; the raw error is a 40-line `<pre>` under it. | `ErrorState` with the Reprovision action inline and the raw error folded. | 4 |
| D6 | S3 | `code` | PENDING-and-authenticated shows "Provisioning is queued and will start shortly." with no estimate; in practice the worker picks it up in seconds. | Same progress component, stage "Queued". | 4 |

### E. New application wizard (`/dashboard/applications/new`)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| E1 | S1 | `code` | **The GitHub URL is a bare text box.** The user signed in with GitHub and granted `repo` scope, so Launchpad can list their repositories; instead they leave to copy a URL. Typos are caught only by a regex. | A repository picker: search over the user's repositories (application-service endpoint using the sealed token), falls back to the URL field when the token or scope is missing. | 5 |
| E2 | S1 | `code` | Dockerfile path, build context and port are typed blind. A wrong port is the most common first-deploy failure and is only discovered after a 3–5 minute build and roll-out. | After a repo is picked: detect `Dockerfile` at the root (and one level down), read `EXPOSE`, prefill port and Dockerfile path, and say what was found. Infer the app name from the repo name. | 5 |
| E3 | S2 | `code` | Four steps (General / Repository / Resources / Environment) for what is one short form once the repo is picked. Each step is a card with two lines of blurb. | Two steps: Repository (picker, branch, detected Dockerfile and port) and Settings (name, infrastructure, size, variables), with a summary. | 5 |
| E4 | S2 | `code` | Size step: "CPU 0.25 vCPU / Memory 0.5 GB" selects with no guidance. "Smallest, about $0.30 a day" is the sentence a first-time user needs. | Size presets (Small / Medium / Large) mapped to the ladder, with the registry's per-size cost hint where the compute has `costs: 'actual'`. | 5 |
| E5 | S2 | `code` | When there is no Active infrastructure the page shows an empty state with the right copy, good; but when the infrastructure is still provisioning the CTA is "View infrastructure" (outline) and nothing says how long is left. | Reuse the progress estimate; link straight to the provisioning infrastructure. | 5 |
| E6 | S3 | `code` | Name field error text is right, but the lowercase coercion (`toLowerCase()`) silently changes what the user typed. | Keep, but show "lowercased" as the hint when it happened. | 5 |

### F. Build and deploy progress (application page)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| F1 | S2 | `code` | The deploy timeline has stage hints ("Building your image, usually a couple of minutes…") but no elapsed time, and the hint strings end in an ellipsis. | `ProgressSteps` with `startedAt` from the current deployment; plain sentences. | 6 |
| F2 | S1 | `code` | On FAILED, the error banner shows the failure hint when the backend matched one, otherwise only the raw `error_message`. There is no one-click way to get to the lines that failed. "Retry" in the header retries blind. | "What went wrong" opens the build log scrolled to the first error line, with the hint beside it; Retry sits next to the explanation. | 6 |
| F3 | S2 | `code` | Build logs are shown inline only while BUILDING/PUSHING; after a failure they are reachable only through *Deployment history → Build logs*, two clicks away from the error. | Keep the latest log open on FAILED. | 6 |
| F4 | S1 | `code` | **Success has no moment.** When the app goes Active, the timeline simply disappears and a "Live URL" row appears in a list of panels. There is no copy button on the URL, no "open" button (the whole row is a link), and no "what next" (webhook for auto-deploy, custom domain). | A success panel the first time an app goes Active: the URL with Copy and Open, "Add the GitHub webhook to deploy on push" and "Add a custom domain" as next steps. | 6 |
| F5 | S2 | `code` | On demo/mock infrastructures the URL row says "placeholder" with a disabled open button and a `title` tooltip. Honest, but a new user on the public demo reads it as broken. | One sentence under the row: "Simulated infrastructure: this URL is not live." | 6 |

### G. Databases (infrastructure page)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| G1 | S2 | `code` | Name validation is the browser's `pattern` + `title` tooltip: on submit the browser shows its own bubble, and the fix ("3 to 31 characters…") is in a `title` attribute. | Inline `Field` error with the fix text, like the wizards. | 7 |
| G2 | S2 | `code` | Engine, version and instance class are three selects with no "recommended" and no cost. `db.t3.micro` means nothing to a first-time user. | Defaults marked, one line per engine from the registry, and a cost hint for the default class where the provider has one. | 7 |
| G3 | S2 | `code` | The toast after Create says "Database queued for provisioning"; the row says "Creating the database. This usually takes 5 to 10 minutes." No email mention, although one is sent (`send_database_create_success`). | Same "safe to leave, we email you" note. | 7 |
| G4 | S2 | `code` | Delete dialog: "Type `name` to confirm. Launchpad takes a final snapshot before it destroys the database." It does not say that apps using it lose their connection, nor how long it takes. | State the consequences: which apps reference it (if known), connection loss, snapshot and its retention, 5–10 minutes. | 7 |

### H. Destructive actions elsewhere in the flow

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| H1 | S1 | `code` | **Delete application**: "Delete `name`? This can't be undone." No mention that the running service, its URL and its deployment history go away, or that the image stays in the registry. One click, no typed confirmation, red button enabled immediately. | Consequences list; typed name when the app is Active. | 7 |
| H2 | S2 | `code` | **Delete infrastructure**: says every cloud resource is destroyed and can't be undone, good, but does not list what that includes (apps, databases **without snapshot**, domains) or how long (15–30 minutes), and the button is enabled immediately. | Consequences list from the adapter; typed name. | 7 |
| H3 | S3 | `code` | Nuke already has a typed confirmation and a step list. Its copy is fine. | — | — |

### I. Copy and terminology (across the flows)

| ID | Sev | Tag | Moment | Fix | PR |
|---|---|---|---|---|---|
| I1 | S2 | `code` | "Onboarding", "infrastructure", "environment", "compute target", "provision", "ExternalId", "policy version" all appear in user-facing copy of the first run. | Terminology agreed with lp-porter-ui: "Connect a cloud account", "Infrastructure", "Application", "Deploy", "Managed database", "Members". Technical nouns only inside the command block and the raw-error fold. | all |
| I2 | S3 | `code` | Toasts use product nouns ("Infrastructure nuked. Everything is removed.", "AWS account added. Run the script to finish onboarding.") where the screen already says it. | Toasts only for actions whose result is not visible on the screen. | all |

## Pending a demo-stack run

These cannot be judged from code or fixtures and are re-checked when the e2e lane runs
(`e2e/stack/run-remote.sh`, test host with ≥ 6 GB free):

- The real latency between the script's callback and the page flipping to "connected" (poll is 5 s; perceived delay is what matters).
- Whether the simulated provisioning stages (network, cluster, registry) are readable at the speed the demo runs them.
- Whether toasts after Create overlap the status strip at 375 px.
- The time-to-first-deploy figure (sign-in to live URL) before and after the fixes.
- The build-log stream under the one-click "What went wrong" on a real failed demo build.

## Fix plan

Small PRs, highest impact first. Each one keeps the roles and names in `e2e/SELECTORS.md`
(or changes them there and in `e2e/tests/` in the same PR), is registry-driven (no provider or
compute id in `app/` or `components/`), and is checked with the UI review harness (axe, console,
CSP, 375/768/1440, light and dark).

| PR | Scope | Findings | Depends on |
|---|---|---|---|
| 1 | First-run checklist on the dashboard home | A1–A5 | nothing |
| 2 | Infrastructure wizard: defaults, recommended, region with the account, cost line, ceilings behind Advanced | B1–B9 | lp-porter-ui-3 primitives (`ChoiceCard`, `Field`, registry `recommended`/`costHint`) |
| 3 | Connect screen: command block, elapsed, timeout and troubleshoot, correct "connected" | C1–C6 | lp-porter-ui-3 (`CommandBlock`) |
| 4 | Provisioning: progress with elapsed and estimate, safe-to-leave with email, logs open while in flight, error with action | D1–D6 | lp-porter-ui-3 (`ProgressSteps`, `ErrorState`) |
| 5 | Application wizard: repository picker, Dockerfile/port detection, inferred name, two steps, size presets | E1–E6 | an application-service endpoint for repositories and repository contents (new, backend) |
| 6 | Build/deploy progress and the success panel; one-click "What went wrong" | F1–F5 | lp-porter-ui-3 |
| 7 | Database dialog validation and defaults; destructive confirmations that state consequences | G1–G4, H1–H2 | lp-porter-ui-3 (`Field`) |

## Measuring

| Metric | Before | After | How |
|---|---|---|---|
| Clicks, sign-in to Deploy pressed | 17–19 | target ≤ 12 | counted from the UI, then confirmed by the click sequence in the e2e specs |
| Typed fields | 5–6 | target 3 (account id, name, repo search) | same |
| Tab switches | 3 | target 1 (CloudShell) | same |
| Screens that wait without an estimate | 2 | 0 | code |
| Time-to-first-deploy on a demo stack | pending | pending | `demo-path.spec.ts` timestamps, once the stack runs |
| axe violations on the flow pages | see `docs/ux-audit/summary.json` | 0 | review harness |

## Screenshots

`docs/ux-audit/` holds the "before" captures from the fixture gateway at 1440 (light) and 375
(light) for each flow screen, named `<route>-<width>-<theme>.png`, plus `summary.json` with the
console, overflow and axe results per capture. "After" captures are attached to each fix PR.
