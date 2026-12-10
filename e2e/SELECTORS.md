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
| Step navigation | `button` **Next**; the last step's submit `button` **Create infrastructure** |
| Name | the textbox labelled **Name** |
| Account / project / subscription id | the second textbox in the form. Its `placeholder` must be a **valid example id**: the suite randomises its digits to make a unique id |
| Compute choice | `group` named **Compute target**, one `button` whose name contains the compute label from capabilities |
| Region | a `button` whose name contains **Region**, which opens a `textbox` **Search regions** and region `button`s named with the region id |
| Onboarding command | the element labelled **Onboarding command** contains the full command text (`LAUNCHPAD_INFRA_ID=…`, `LAUNCHPAD_ONBOARDING_TOKEN=…`) |
| Connected | visible text ending in **connected** (for example "GCP project connected"), then a `button` **View infrastructure** |

## Infrastructure and application pages
| Thing | Role / name |
|---|---|
| Infra page title | `heading` level 1 = the infrastructure name |
| Status | the text **Active** is visible once provisioned |
