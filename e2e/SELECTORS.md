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
| Compute choice | `group` named **Compute target**, one `button` whose name contains the compute label from capabilities, minus any trailing `(…)` (the card shows the kind separately) |
| Region | a `button` named **Region** with `aria-expanded`, which opens a `textbox` **Search regions** and a `listbox` of `option`s whose names contain the region id |
| Onboarding command | the element labelled **Onboarding command** contains the full command text (`LAUNCHPAD_INFRA_ID=…`, `LAUNCHPAD_ONBOARDING_TOKEN=…`) |
| Connected | visible text ending in **connected** (for example "GCP project connected"), then a `button` **View infrastructure** |

## Infrastructure and application pages
| Thing | Role / name |
|---|---|
| Infra page title | `heading` level 1 = the infrastructure name |
| Status | the text **Active** is visible once provisioned |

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
| Logs | `log` named **Build logs** (in the build-log dialog) and `log` named **Runtime logs**; each line is a direct child element. Buttons **Load logs** and **Live** (exact) |
| In-account build lines | in a demo AWS build log, lines starting **Staging the source in**, **Starting build project** and **Build output also goes to the log group** (server copy from `build_logs_service`, not UI copy) |
| Rollback | the preview `dialog` with `button` **Confirm rollback**; afterwards `button` **Resume auto-deploy on push** |
| Delete app | `button` **Delete** (exact) |

## Organization
| Thing | Role / name |
|---|---|
| Members page | `/dashboard/organizations/<id>/members` lists each member's user name |

## Phone layout
| Thing | Role / name |
|---|---|
| Menu | `button` **Open navigation** opens the same **Main** `navigation` |
| Layout | no page-level horizontal scroll at 375 px |

## Role gates
`e2e/tests/roles.spec.ts` checks the controls above against `launchpad-frontend/lib/org-matrix.ts`. Change the matrix and the expectations follow. Rename a control and update the gate list there.
