# What the e2e suite relies on in the UI

The suite finds things the way a screen-reader user does: by role and accessible name. It doesn't
use CSS classes, DOM structure or copy that isn't also an accessible name. A redesign can change
any of the visuals freely. **Keep the roles and names below, or change them here in the same PR.**
If a name has to change, update the matching spec in `e2e/tests/` too, and CI catches the rest
(`pnpm list-tests` runs on every PR; the full run is the manual/nightly lane).

## App shell
| Thing | Role / name |
|---|---|
| Sidebar | `navigation` named **Main**, with links **Overview**, **Infrastructure**, **Applications** (exact names) |
| Page title | exactly one `heading` level 1 per page: Overview `Welcome…`/`Overview`, **Infrastructure**, **Applications**, **Settings**, **New infrastructure** |
| Sign-in | `/auth/callback#access_token=…&refresh_token=…` keeps working (the demo seed's sign-in link) |

## New infrastructure wizard (`/dashboard/infrastructures/new`)
| Thing | Role / name |
|---|---|
| Entry point | a `link` named **New infrastructure** or **Add infrastructure** on `/dashboard/infrastructures` |
| Provider choice | `group` named **Cloud provider**. One `button` per provider whose accessible name **starts with** the provider label from capabilities (`AWS`, `Google Cloud`, `Azure`, …) |
| Provider status | a Beta provider's card shows the exact text **Beta** (a chip whose `title` is the one-line note "Beta: live and real-capable, not yet verified on a real account."); a Preview compute target (the Docker host VMs) shows **Preview**. GA shows neither |
| Step navigation | `button` **Next**; the last step's submit `button` **Create infrastructure** |
| Name | the textbox labelled **Name** |
| Account / project / subscription id | the second textbox in the form. Its `placeholder` must be a **valid example id**: the suite randomises its digits to make a unique id |
| Region | on the same step as the account id: a `button` named **Region** with `aria-expanded`, which opens a `textbox` **Search regions** and a `listbox` of `option`s whose names contain the region id. Absent for a provider with no regions |
| Compute choice | the last step: `group` named **Compute target**, one `button` whose name contains the compute label from capabilities, minus any trailing `(…)` (the card shows the kind separately) |
| Cost estimate | on the compute step, text starting **About $** and ending **while it exists**, plus a disclosure whose summary is **What this includes** (absent when capabilities carry no `baseline_cost`) |
| Automatic deletion | the last step's `combobox` labelled **Delete automatically after** (options **Off**, and **Organization default (…)** when the org has one, then 1 to 30 days) |
| Connect mode (providers reached more than one way, e.g. a cluster you bring) | a `group` labelled by the question **Is your cluster reachable from the internet?** holding `button`s with `aria-pressed`; picking one changes the command (`LAUNCHPAD_CONNECT_MODE=direct|agent`) |
| Onboarding command | the element labelled **Onboarding command** contains the full command text (`LAUNCHPAD_INFRA_ID=…`, `LAUNCHPAD_ONBOARDING_TOKEN=…`) |
| Connected | visible text ending in **connected** (for example "GCP project connected"), then a `button` **View infrastructure** |

## New application wizard (`/dashboard/applications/new`)
| Thing | Role / name |
|---|---|
| Repository picker | a `combobox` named **Search your repositories** (`aria-activedescendant` follows ArrowUp/ArrowDown, Enter picks, Escape clears the text) filtering a `listbox` named **Your repositories** of `option`s whose names contain `owner/repo` (the source label, **Private**, the default branch and the update time are in the name). Most recently picked first, then by name. The list merges every connected source; with two or more, a `group` named **Source** offers `button`s **All** and one per source with its count (`aria-pressed`). A source that fails shows a row in the `list` named **Sources that could not be listed** (its message, then **Retry \<source\>** or **Reconnect \<source\>**) while the others still list; a status line **Searching \<source\>…** shows while a source that filled its 100-repository cap is searched on its side. With no source connected the picker shows **No code source is connected** and one **Connect \<source\>** button per source. On a demo stack the list is fixed and includes **hello-launchpad** |
| Fallback | a `button` **Paste a URL instead** reveals the textbox labelled **GitHub URL** |
| One screen | there are no steps and no **Next**. Choosing a repository shows the `region` **Detected plan** with the rows **Build** (for example **Dockerfile at Dockerfile**), **Folder** (only when the project sits in a subfolder and the build context was filled in), **Branch**, **Port** (or **Kind** for a worker or cron job), **Runs on** and **Size**; the textbox **App name** (defaults to the repository name, lowercased); the `switch` **Redeploy on every push to \<branch\>** (`aria-checked`, on by default) with its note; and the primary `button` **Deploy** (exact name), enabled as soon as the plan is ready. A status line beside it says why it is disabled, when it is. On a demo stack **hello-launchpad** is Dockerfile port 8080 and **storefront** is port 3000 with a `.env.example` naming `DATABASE_URL` and `SESSION_SECRET` |
| Runs on | one account: its name and the provider / compute / region line (with the **Beta** or **Preview** chip and its one-line note when it applies); several: a `combobox` named **Deploy to**; none: the link **Connect a cloud account** (to `/dashboard/infrastructures/new?return=…`, which offers **Continue deploying** once connected); an account still being set up: its name and **is being set up**, and Deploy unlocks on its own |
| Advanced settings | a `button` whose name starts **Advanced settings** (`aria-expanded`, collapsed by default) controlling the `region` **Advanced settings**: textboxes **Branch** and **Port** (the detected port of the repository chosen now, never the previous one; accepts 1 to 65535; a value outside it shows **Use a whole number from 1 to 65535.**), the combobox **Build with** (only when buildpacks are on), **Dockerfile**, **Build context**, the app kind (below), **Machine size** (VM targets), **Description**, **Environment variables**, **Attach a database** (checkboxes, only when the account has an active database) and the `switch` **Deploy pull request previews** (only when the platform has previews) |
| Environment variables | `button`s **Upload .env**, **Paste .env** (`aria-expanded`) and **Add**; the textbox **Paste a .env file** with `button` **Add variables** (reads `KEY=VALUE`, quotes, comments and `export`); rows with textboxes **Variable name, row N** and **Value, row N**; a value whose name looks secret (`SECRET`, `TOKEN`, `PASSWORD`, `KEY`, `DATABASE_URL`) is a password field with `button` **Show value, row N** / **Hide value, row N**; a name the repository's `.env.example` asks for and nobody filled shows the chip **Needed**; an empty row is not sent |
| After Deploy | the browser lands on `/dashboard/applications/<id>`: the progress list **Deploy progress** with stages **Fetching source**, **Building**, **Pushing image**, **Rolling out**, **Live**; a `button` **Build log** (`aria-expanded`) that folds the streaming log; once live, the `region` **\<app\> is live** with the URL as a link, `button` **Copy URL** and **Got it**, then the `region` **Next steps** (custom domain, variables, database). A failure shows the alert **The last deploy failed** with **How to fix** and the buttons **Retry** and **Edit settings** (opens the **Edit application** sheet) |
| App kind (only when the platform reports background jobs enabled) | under Advanced settings, a `group` named **What are you deploying** with `button`s **Web service**, **Background worker**, **Cron job** (`aria-pressed`); a kind the target cannot run is `disabled` and its description reads **Not available on this target yet**. The **Port** textbox is absent for a worker or cron job |
| Build commands | under Advanced settings, after the build fields: textboxes **Install command**, **Build command**, **Start command** (each with the label suffix **Optional**; match with `/^Start command/`), each with a one-line hint and a placeholder showing what Launchpad detected. A Dockerfile build offers only **Start command** (hint: replaces the image's CMD); buildpacks offer the fields the detected stack honours (Node: all three, other stacks: Start). Too long or multi-line input sets `aria-invalid` and shows **Keep it under 255 characters.** or **Use a single line.** with the fix, and holds back **Deploy**. A `group` named **What runs** lists one line per visible field, such as **Start: node server.js (your command)** or **Install: npm ci (detected)**. A worker or cron job keeps its own **Start command** under the app kind and gets no second one here |
| Cron job | textboxes **Start command**, **Schedule**, **Time zone**; a polite live region (`#cron-preview`) with "Runs ..." and three next run times, or the error; `group` **If a run is still going when the next one is due**; textboxes/spinbuttons **Time limit (seconds)** and **Retries**. **Deploy** is disabled while the schedule is invalid |

## Infrastructure and application pages
| Thing | Role / name |
|---|---|
| Infra page title | `heading` level 1 = the infrastructure name |
| Status | the text **Active** is visible once provisioned |

## Cost and trial mode (infrastructure page)
| Thing | Role / name |
|---|---|
| Estimate | `region` named **Estimated cost**; absent when the backend sends no estimate. A `list` named **Estimated cost per application** gives one row per application with its month estimate (**sleeping** or **not deployed yet** when it is not running) |
| Idle banner | a `status` titled **This infrastructure looks unused** with `button` **Delete everything** (owner only; opens the **Delete everything** dialog) |
| Trial timer | `region` named **Automatic deletion**: when on, text **Deletes itself in …** and `button`s **Extend by 1 day**, **Extend by 7 days**, **Turn off**; when off (owner only), textbox **Hours (1 to 720)** and `button` **Turn on** |

## Application page
| Thing | Role / name |
|---|---|
| Estimate | a section headed **Estimated cost** with text starting **About $** and ending **in your account**, then **Estimate, not a bill.** and the price region; absent when the backend sends no estimate for the app |

## Overview
| Thing | Role / name |
|---|---|
| Still running | `region` named **Still running**: the total as **$X/day**, one `link` per infrastructure to its page (simulated ones say **Simulated** instead of a cost) |

## Delete everything dialog (customer-run removal)
| Thing | Role / name |
|---|---|
| Get the command | after a completed run that left items for the customer, `button` **Get the removal command**, then the element labelled **Removal command** (starts with the `curl -fsSL <pinned url> -o <script> &&` download) |

## Your cloud (`/dashboard/infrastructures/<id>/cloud`, providers whose capabilities say `discovery: true`)
| Thing | Role / name |
|---|---|
| Entry point | a `link` whose name starts with **Your cloud** (its content, summary line included) on the infrastructure page once the account is connected |
| Page title | `heading` level 1 **Your cloud** |
| Sections | a `tablist` named **Inventory sections** with one `tab` per section whose name starts with the section label from the API (`Networks`, `Compute`, `Kubernetes clusters`, `Containers`, `Databases`, `Load balancers`, `Storage`, `Registries`, `DNS`, `CDN`, `Identity`, `Observability`, in that order; the first is `Networks`), then a `tab` **Findings** (with its count) and a `tab` **Topology** |
| Filters | a `searchbox` named **Search inventory**; a `group` named **Managed by** with `aria-pressed` buttons **All**, **Launchpad**, **Existing**; a `combobox` **Resource kind** when a section has several kinds; a `combobox` **Signal** when a section has flagged rows; a `group` named **Regions** with the **Looked in** chips and the **Add region** button |
| Refresh | a `button` **Refresh** (reads the account again) |
| Export | a `button` **Export** opening a menu with **CSV of the filtered rows** and **JSON of the filtered rows** |
| Rows | a `table` whose first column is the resource name; `columnheader`s **Name**, **Status**, **Signals**, **Region**, **Created**, **Est. cost** carry `aria-sort`; each row with a console link has a `link` named **Open \<name\> in the \<provider\> console**; clicking a row (or Enter on it) opens the drawer |
| Drawer | a `dialog` named by its title, the resource name (the `aria-label` **\<name\> details** is overridden by the title's `aria-labelledby`), with `region`s **Attributes**, **Tags**, and when present **Signals**, **Related** and one per detail table (**Inbound rules**, **Routes**, **Listeners**, …); buttons **Open in the \<provider\> console**, **View topology** (networks), **Show what is in it** (networks and subnets), and for a Launchpad-managed row, owners and admins only, a `link` **Remove with the infrastructure** (opens the infrastructure page with the **Delete everything** dialog) |
| Actions | in the drawer, when the provider has actions for the row, a `region` named **Actions** with one `button` per action in the API's catalog (`action_catalog[].label`: **Start**, **Stop**, **Reboot**, **Edit tags**, **Delete volume**, **Delete security group**, **Release Elastic IP** on AWS); owners and admins only (others see them disabled with the role hint), disabled with the reason on a Launchpad-managed row or the wrong state. A click opens a `dialog` named by `action_catalog[].title` (**Stop this instance?**) that states the consequence, with **Cancel** and a confirm `button` named like the action; a delete adds a `textbox` **Type \<name\> to confirm** and keeps the confirm button disabled until it matches. **Edit tags** shows a `list` named **Tags** (each value a `textbox` **Value of \<key\>**, each a `button` **Remove tag \<key\>**), `textbox`es **New tag key** and **Value**, **Add tag** and **Save tags**. A refused grant shows a `status` titled **Allow actions: refresh policy** with a **Refresh policy** button |
| Topology | a `region` named **Network topology** with a `combobox` **Network**; the header reads **N subnets · N resources**; each resource is a `button` named **\<name\>, \<kind\>** |
| Findings | the **Findings** tab shows `group`s **Finding type** (All, Public exposure, Cost leak, Hygiene, Versions) and **Severity** (Any severity, High, Medium, Low, Info), then a `table` whose finding titles are `button`s, each row ending in a `link` **Open \<name\> in the \<provider\> console** (existing) or, for owners and admins, **Remove \<name\> with the infrastructure** (Launchpad-managed); with nothing to show, a `heading` **Nothing to flag** |
| Simulated | on a demo stack a `status` region titled **Simulated inventory** |
| No access | a `status` region whose title starts with **No access to**, listing the actions to grant |
| Not listed yet | a `status` region whose title ends with **are not listed for \<provider\> yet** for a section the provider's adapter does not read |
| Overview | a `region` named **Your cloud** on `/dashboard` once an account has been read, with tiles **Networks**, **Clusters**, **Databases**, **Findings** |
| Command palette | entries **Your cloud: \<infra name\>** and **Findings: \<infra name\>** per connected infrastructure (group **Your cloud**) |
| Deep links | `?view=findings`, `?view=topology`, `?category=<category>`, `?flag=<flag>` select the view on load; `/dashboard/infrastructures/<id>?action=delete-everything` opens the **Delete everything** dialog |

## Databases (infrastructure page)
| Thing | Role / name |
|---|---|
| Open the dialog | `button` **New database** (or **Create a database** in the empty state) |
| Dialog | `dialog` named **New database**, textbox labelled **Name**, submit `button` **Create database** |
| Row | a `listitem` containing the database name, with a `button` **Delete \<name\>** |
| Delete | `dialog` named **Delete database**, textbox labelled **Database name**, `button` **Delete** |

## Application page
| Thing | Role / name |
|---|---|
| Deploy | `button` **Redeploy**; a toast containing **queued** |
| History | a `region` named **Deployment history** (a section labelled by its heading), one `listitem` per deploy, newest first, each with `button`s **Build logs** and **Roll back** |
| Logs | `log` named **Build logs** (in the build-log dialog) and `log` named **Runtime logs**; each line is a direct child element. Runtime logs load on open; buttons **Refresh** and **Live** (exact) |
| Rollback | the preview `dialog` with `button` **Confirm rollback**; afterwards `button` **Resume auto-deploy on push** |
| Delete app | `button` **Delete** (exact) |
| Health | on a running app, beside the status text, one of **Healthy**, **Degraded**, **Unhealthy** (its `title` is the reason); demo infrastructures add "Simulated" to that title. Sleeping, Deploying and Failed show only the status text |
| Email alerts | in the **Observability** section a `switch` named **Email alerts** (on by default; disabled for roles that cannot edit the app); toggling it toasts **Email alerts on** or **Email alerts off** |
| Metrics | the **Metrics** heading with a **Simulated** chip on demo infrastructures (was **Sample data**); an unavailable series shows its reason in place of a number |

## Organization
| Thing | Role / name |
|---|---|
| Default timer | in Settings > Organization, the textbox **Hours (1 to 720, empty for off)** with `button` **Save** (owner only) |
| Members page | `/dashboard/organizations/<id>/members` lists each member's user name |

## Phone layout
| Thing | Role / name |
|---|---|
| Menu | `button` **Open navigation** opens the same **Main** `navigation` |
| Layout | no page-level horizontal scroll at 375 px |

## Sign-in, passwords and invitations
| Thing | Role / name |
|---|---|
| Sign-in card (`/login`) | one card: `heading` level 1 **Sign in to Launchpad**, one `button` **Continue with \<provider\>** per enabled provider (GitHub always, then Google, GitLab and Bitbucket when enabled; each marks **Last used** as its description when it was the last method used in this browser), a `separator` named **or**, textboxes labelled **Email** and **Password** (exact), `button` **Sign in** (exact), `button` **Forgot your password?**. After a provider proved an email that already has an account (`?error=account_exists`) an `alert` says **This email already has an account.** and the matching control is focused. A wrong password always answers **Wrong email or password.** |
| Sign-up and more providers (`/login`, only when the platform enables them) | `button` **Continue with Google** (and any other provider the methods list names); `button` **Create an account** (when email sign-up is enabled) turns the same card into `heading` **Create your account** with textboxes **Email** and **Password** (live rules list, `button` **Send code** disabled until the policy is met); then `heading` **Check your email** with the textbox **Code**, `button` **Create account** (disabled until the code is 6 digits) and a `button` **Send another code** that reads **Send another code in \<n\>s** and is disabled during the 60 second wait; `button` **Back to sign in** on both steps. The password is held until the code is entered and sent with it |
| Forgot password | `button` **Send code**, then `heading` **Enter the code** with the textbox **Code**, `button` **Continue**, and a `button` **Send another code** that reads **Send another code in \<n\>s** and is disabled during the 60 second wait; then `heading` **Choose a new password** with the textbox **New password** and `button` **Update password** (disabled until the policy is met); success text **Password updated. Sign in with the new one.** |
| Wrong credentials | a toast starting **Wrong email or password.** (the page must not reload) |
| Activation link (`/auth/authenticate-with-otp?email=…&otp=…`) | `heading` level 1 **Confirm your email**, textbox **Password (optional)** with the hint **10 to 72 characters.**, `button` **Continue** |
| Change password (Settings > Profile) | `button` **Change password**, textboxes **Current password**, **New password** (exact), **Confirm new password**, submit `button` **Change password**; errors in a `role=alert`, success in a `status` starting **Password changed**; a GitHub-only or Google-only account sees the `heading` **Password** with text containing **signs in with GitHub** and no form |
| Connected accounts (Settings > Profile) | `heading` level 2 **Connected accounts** and a `list` named **Connected accounts** with one `listitem` per source (**GitHub**, plus **GitLab** and **Bitbucket** when the platform offers them). Each item shows a status chip (**Connected**, **Needs reconnect** or **Not connected**), the account handle and **Connected \<date\>**, with a `button` **Connect \<label\>** (**Reconnect \<label\>** when it needs one) and **Disconnect \<label\>**. **Connect GitHub** leaves for GitHub and returns to `/dashboard/settings` (success toast **GitHub connected.**, or a toast with the reason); **Connect GitLab** and **Connect Bitbucket** open an inline `form` named **Connect \<label\> with an access token** with the textbox **Access token** (or the provider's own token label), an optional **Self-managed server address** (https) and a submit `button` **Connect \<label\>**. **Disconnect \<label\>** opens a `dialog` named **Disconnect \<label\>?** that names the applications deploying from it, says they keep running and that auto-deploy on push stops; its confirm `button` is **Disconnect \<label\>**. A `list` named **Sign-in methods** shows **Email and password** and **Link \<provider\>** for a provider that can be linked. The token dialog still opens from the New application wizard's source picker and the first-run **Connect your code** step (`region` named **Connect your code**, `list` named **Code sources**, `button` **Skip for now**) |
| API tokens (Settings > Profile) | `heading` level 2 **API tokens** and `button` **Manage API tokens** (loads the card); then form **Create token** with textbox **Token name**, radios **Read** and **Deploy** (group **Scope**), combobox **Organization** (only with more than one organization), combobox **Expires after**, `button` **Create token**; the secret appears once in region **Copy your new token now** with buttons **Copy Token**, **Copy Sign in command**, **Copy Environment variable** and `button` **I have copied it**; table **Your API tokens** with a column Status (**Active**, **Expired**, **Revoked**) and per row `button` **Revoke token \<name\>**, which opens a dialog **Revoke token** with `button` **Revoke token**; when the feature is off the text **API tokens are not enabled on this deployment.** |
| Invite by email (`/dashboard/organizations/<id>/members`) | textbox **Email** (exact), `button` **Invite** (exact), toast **Invitation sent to \<email\>**, per pending invitation a `button` **Revoke invitation for \<email\>** |
| Accept page (`/invitations/accept#token=…`) | level 1 headings **Sign in to accept your invitation** (on `/login`), **This invitation was sent to a different email**, **This invitation can't be used**, **Something went wrong** (with `button` **Try again**), **Already a member**; `button` **Sign out and use another account**; success toast **You joined \<org\> as \<role\>.** |
| Failure fix card (application page, failed deploy) | `alert` containing **The last deploy failed**: the cause, then the text **How to fix** with a numbered `list` of `listitem` steps, an optional code block (`figure`, its text labelled with the snippet title, with a `button` **Copy**), a `link` named by the hint's action when a setting fixes it (for example **Set a Start command in Advanced settings**, to `?edit=start_command`, which opens the **Edit application** sheet with that textbox focused and then drops the query), and for an unrecognised failure a `link` **Report this**. The raw error stays inside `Show the raw error` (`<details>`, text labelled **Raw error**) |
| Fix pull request (failure card, and the New application plan notice when the repository cannot be deployed as it is; only with the platform flag `fix_pull_requests`) | a `button` **Create a pull request with this fix** (**merge request** on GitLab; with several fixes each reads **Create a pull request to \<fix title\>**, carrying `data-fix-id`) next to **Retry** and **Edit settings**. It opens a `dialog` whose `heading` is the fix title and which lists the repository, **Opens against**, **New branch** (`launchpad/fix-<id>`) and **Committed as** (`<login> on <provider>`), then one `region` named **Changes to \<path\>** per file: a read-only table whose rows carry line numbers (a mode-only file shows **Mode 100644 to 100755: marked executable** instead). The primary `button` **Create pull request** (disabled with the reason when the stored sign-in cannot write, beside `button` **Reconnect with write access**), then the text **Pull request opened** (or **A pull request for this fix is already open**), **We will redeploy when you merge it** (or the click-Redeploy sentence when auto-deploy is off) and a `link` **View the pull request on \<provider\>**. A refusal shows an `alert` inside the dialog with the cause and a numbered list of steps |

## Role gates
`e2e/tests/roles.spec.ts` checks the controls above against `launchpad-frontend/lib/org-matrix.ts`. Change the matrix and the expectations follow. Rename a control and update the gate list there.
