# Launchpad UI design

One design language for every surface: landing, docs, sign-in, the dashboard shell and
every page inside it. Tokens live in `launchpad-frontend/app/globals.css`; this file is
the reasoning and the rules. When the two disagree, fix whichever is wrong in the same PR.
`docs/UI_STANDARDS.md` is the bar a PR is reviewed against: what we took from the reference
product, component rules, copy rules, what to avoid, and the sources of the third-party marks.

## Direction: the control room

Launchpad deploys into the customer's own cloud account. The UI is a calm instrument
panel over someone else's infrastructure: precise, quiet and legible at a glance.
It is not a marketing surface.

- **Ink, not colour.** Neutrals are warm graphite, not the cool blue-grey every dashboard
  uses. Primary actions are ink: near-black in light, near-white in dark. Colour appears
  only when it means something.
- **One accent, and it means "in motion".** Cobalt (`--brand`) marks progress
  (provisioning, building, deploying), focus, links and the current selection. It is never
  decoration.
- **Data is set in mono.** Regions, account ids, ARNs, SHAs, versions, instance classes
  and costs use Geist Mono with tabular numerals, so columns align and ids read as ids.
- **Provider identity comes from the registry.** AWS, Google Cloud, Azure and Kubernetes
  marks, labels and colours come from `lib/providers/*` (`ProviderAdapter.mark`, the official
  mark as path data from `lib/providers/marks.ts`, `.shortLabel`, `.label`, `.compute[*]`).
  A component never names a provider.
- **One memorable thing per screen.** The status rail on a list, the timeline on a detail
  page, the setup command on onboarding. Everything else stays out of its way.

Reference quality bar: Vercel, Railway, Linear, Porter. We borrow their discipline,
not their look: no purple gradients, no glass cards, no glowing borders.

## Typography

| Role | Face | Notes |
|---|---|---|
| Display (h1–h4, brand) | Instrument Sans, `wdth` 94% | `font-display`; tight tracking (-0.018em), `text-wrap: balance` |
| UI and body | Geist | `font-sans`; base UI size is 13px (`text-sm`) |
| Data | Geist Mono | `font-mono`, or the `.data` utility (mono, xs, tabular) |

All three load through `next/font/google`, so they are self-hosted at build time and the
CSP (`font-src` falls back to `'self'`) needs no change.

Scale (`@theme` in `globals.css`):

| Token | Size / line | Use |
|---|---|---|
| `text-2xs` | 11 / 16 | chips, sidebar section labels |
| `text-xs` | 12 / 17 | metadata, table secondary text, eyebrows |
| `text-sm` | 13 / 20 | **default UI text** |
| `text-base` | 16 / 24 | inputs on mobile (prevents iOS zoom), long-form docs |
| `text-lg` | 17 / 24 | card titles that lead a page section |
| `text-xl` | 21 / 28 | dialog titles, section heads |
| `text-2xl` | 26 / 32 | page titles (`PageHeader`) |
| `text-3xl`–`5xl` | 34–60 | landing and docs headings only |

Rules: sentence case everywhere, including buttons and headings. No all-caps tracking
labels. The `.eyebrow` above a title is Geist Mono 12px. Numbers that change in place
(costs, counts, durations) get `tabular`.

## Colour

Defined in OKLCH. Every text pairing below is checked against WCAG AA (4.5:1 for body
text) in both themes; the numbers are recorded in the PR that set them (#272).

| Token | Light | Dark | Meaning |
|---|---|---|---|
| `--background` | warm paper `0.988` | graphite `0.16` | page |
| `--card` / `--surface-2` | white | `0.19` | raised surfaces |
| `--surface-1` / `--surface-3` | `0.972` / `0.948` | `0.18` / `0.235` | insets, wells, hover |
| `--foreground` | ink `0.2` | `0.95` | primary text |
| `--muted-foreground` | `0.47` (6.6:1) | `0.71` (7.5:1) | secondary text |
| `--faint` | `0.52` (4.7:1 on every light surface) | `0.6` (4.9:1) | tertiary text, idle icons |
| `--primary` | ink | near-white | primary button fill |
| `--brand` | cobalt `0.53 0.19 258` (5.2:1) | `0.74 0.13 255` (8.4:1) | progress, focus, links, selection |
| `--success` | green 155 | green 155 | healthy, active, verified |
| `--warning` | amber 65 | amber 78 | needs attention, pending, Preview chip |
| `--info` | = `--brand` | = `--brand` | informational, Beta chip |
| `--destructive` | red 27 | red 25 | failed, error, delete |

Each status colour has a `-soft` partner (`bg-success-soft`, `bg-warning-soft`,
`bg-destructive-soft`, `bg-brand-soft`) for banner and chip backgrounds. Text on a soft
background uses the full-strength status colour.

Hue separation is deliberate: cobalt (258) vs amber (65) vs red (27) vs green (155) means
"in progress" can never be misread as "failed" or "warning", including for most colour
vision deficiencies, because the dot is always paired with a text label.

**Provider colours** are not tokens. They appear only inside the official provider mark
(`adapter.mark`, 14–32px, on the page background, never in a tinted square). Never tint a
card, border or chart series by provider.

## Space, radius, elevation

- **Space:** Tailwind's 4px scale. Page gutters `px-4 sm:px-6 lg:px-8`; page top `py-6
  lg:py-8`; sections `space-y-8`; inside a card `p-4` (dense) or `p-5`; between a label
  and its control `gap-1.5`.
- **Radius:** `--radius` is 6px (`rounded-lg`, cards and dialogs). Controls use
  `rounded-md` (5px), chips `rounded-sm` (4px), avatars `rounded-full`.
  Never mix radii inside one component.
- **Elevation:** four levels, all tokens (`--elev-1..4` → `shadow-card`, `shadow-raised`,
  `shadow-popover`, `shadow-overlay`). In dark mode shadows are nearly invisible, so the
  dark tokens add a 1px inner top highlight instead. Lists and tables are flat; only
  floating things (menus, dialogs, toasts) cast a real shadow.
- **Borders:** one hairline weight (1px, `--border`). Separation comes from borders and
  surface steps, not from shadows.

## Motion

- Durations: `--duration-fast` 120ms (hover, press), `--duration-base` 180ms (state
  change), `--duration-slow` 320ms (enter/exit, page reveal). Easing: `--ease-out-expo`
  for enters, `--ease-out-quart` for state, `--ease-in-out` for loops.
- Animate `transform` and `opacity` only. Never animate width, height, top or left.
- Nothing shifts layout: skeletons have the final size, banners reserve space or slide over.
- One orchestrated moment per page at most (the staggered `.reveal` on first paint);
  live status uses a slow opacity pulse on the status dot, nothing else.
- `prefers-reduced-motion: reduce` disables every non-essential animation (global rule in
  `globals.css`, must stay). Every animated element is fully visible without its animation.
- CSS first (`@keyframes`, transitions, `@starting-style`, scroll timelines). Reach for
  `framer-motion` only for enter/exit of conditionally rendered content.

## Components

The building blocks, in `launchpad-frontend/components`:

| Component | Use |
|---|---|
| `layout/sidebar`, `layout/header` | app shell: 240px sidebar (org switcher, nav with an accent rail on the active item), 48px header (mobile menu, theme, account) |
| `layout/page-header` | every dashboard page: `title`, `description`, `meta` (badges), `actions` |
| `ui/button` | `default` is ink. `outline` for secondary, `ghost` for toolbars, `destructive` (soft red) for delete. One `default` per view |
| `ui/status-badge` | the only way to show a lifecycle status. Dot plus label; in-progress states pulse. `statusTone(status)` and `TONE_DOT` expose the same tone map for other signals |
| `StatusRail` (`ui/data-table`) | 2px status-tone rail on the leading edge of a row or card (lists, overview cards, detail sections). Always paired with a `StatusBadge` in the same row |
| `FilterToggle` (`ui/data-table`) | segmented filter: `role=group` + `aria-pressed` buttons, optional registry icon and count |
| `provider-mark`, `infra-meta` | provider mark, provider / compute / region line, `StatusChip` (Beta in `--info`, Preview in `--warning`; the `title` carries the one-line note). Registry-driven |
| `ui/card`, `.panel`, `.panel-inset` | surfaces. Prefer a bordered list over a grid of cards |
| `ui/data-table` | lists of infrastructures and applications: sortable, searchable; `HEAD_ROW`, `ROW`, `CELL` class constants |
| `ui/empty-state` | every empty list: what it is, why it is empty, one action. Dotted backdrop (`.dot-grid`) |
| `ui/skeleton` | loading, at final size. No spinners for page loads |
| `.data` | mono key/value data: ids, regions, ARNs, SHAs |

Status timelines (`ui/status-timeline`, from #263) and breadcrumbs (`ui/breadcrumbs`) take
these tokens as-is. Wizards put a live summary rail beside the steps at `lg+`
(`infrastructures/new/_components/wizard-summary.tsx`), built only from registry fields.

## Multi-cloud information design

- Every infrastructure is identified by the triple **provider / compute / region**,
  rendered by `InfraMeta`, always in that order and always with the status chip when the
  target is Beta (the provider) or Preview (a VM compute target). Region is mono.
- Compute is described by its registry `kind` (`containers` or `kubernetes`) and `label`;
  sizing, cost source (`actual` vs `estimate`) and endpoint naming come from the
  descriptor too. A cost marked `estimate` is labelled "Estimated" next to the figure.
- Database engines show the provider's own product name from `adapter.databases[*].label`.
- Feature availability (`adapter.features.*`) hides an action; it never shows a disabled
  button with no explanation.

## Do and don't

Do:
- Say what is happening and what the user can do next, in product voice: short, literal,
  no exclamation marks. "Provisioning the VPC and cluster. Usually 5 to 10 minutes."
- Show real state honestly: Beta providers are labelled Beta everywhere (live, real-capable, not yet
  verified on a real account) and Preview targets Preview.
- Keep one primary action per view; put destructive actions in a danger zone or menu.
- Design loading, empty, error and success for every surface.
- Keep every interactive element reachable by keyboard with a visible focus ring.

Don't:
- Branch on a provider or compute type in a component (`provider === 'aws'`). Add a field
  to the adapter or descriptor instead.
- Use emoji, decorative gradients, glow, glass or grain.
- Use colour without a text label to convey state.
- Hardcode colours, shadows or radii; use the tokens.
- Add a second UI library, icon set or animation library. Icons are Lucide.
- Load anything from a third-party origin at runtime (fonts, scripts, images) outside
  what the CSP in `deploy/ec2/Caddyfile` already allows.

## Verifying a UI PR

Use the review harness in `launchpad-frontend/scripts/ui-review/` (see its `README.md`): a
zero-dependency fixture gateway with AWS, Google Cloud and Azure infrastructures in every state,
and a Playwright + axe runner that serves pages with the production CSP. Keep the roles and
accessible names listed in `e2e/SELECTORS.md`, or change them there and in `e2e/tests/` in the
same PR: the browser regression suite locates by role and name.

## Review checklist for a UI PR

1. `pnpm lint`, `npx tsc --noEmit`, `pnpm build` green.
2. Screenshots at 375, 768 and 1440 wide, light and dark, for every changed page.
3. axe: no violations on changed pages. No console errors or CSP violations.
4. Keyboard pass: tab order, focus visible, dialogs trap and restore focus.
5. Reduced motion: page is complete with animations off.
6. No provider names in component code (`rg "'aws'|'gcp'|'azure'" components app`).
