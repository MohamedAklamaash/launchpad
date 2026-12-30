# UI standards

What "finished" means for a Launchpad screen. `docs/UI_DESIGN.md` is the design language and
the token table; this file is the bar every PR is held to, written after studying the public
site, pricing page, docs and product frames of Porter (porter.run), the product the owner holds
up as the reference. We copied their discipline, not their brand: none of their type, colour,
assets, copy or code appears here.

## What the reference does well, and what we take

Measured on porter.run at 1440 and 375 (December 2026):

| They do | Why it works | Our rule |
|---|---|---|
| Ink on paper. Black type, white page, one accent, three flat section tints. No gradients, no glow, no glass. | Colour never competes with content, so the one accent always means something. | One accent (cobalt, `--brand`), used only for progress, focus, links and selection. Status colours mean state. Everything else is neutral. |
| Two typefaces with strict roles: a wide grotesk for prose and headings, its mono sibling for navigation, buttons, labels, prices and footers. | Mono labels say "instrument panel"; sans prose says "we wrote this for you". | Geist for UI and prose, Geist Mono for eyebrows, data, ids, versions and code. Instrument Sans for display. Never a third face. |
| Headings are big and tight (76px, -2% tracking at 1440; 40px at 375), body is 16–18px with a 1.5 line height, UI chrome is 14px. | The hierarchy is visible from across the room; nothing in between competes. | Landing h1 60px / 36px at 375, tracking -0.02em. Section h2 34px. UI text stays 13px. One size step per level; no "slightly larger than body" paragraphs. |
| Buttons are rectangles with a 1px border, 7×14 padding, ink filled or ink outlined, never more than one filled button in view. The primary ends with an arrow. | The eye finds the next action without hunting. | One `default` (ink) button per view. Secondary is `outline`, toolbars are `ghost`. Arrows only on the primary call to action of a public page. |
| Content width 1328px at 1440 (56px gutters), 24px gutters at 375. 96px between a section title and its content, 140–200px between sections on public pages. | Air separates sections; borders separate rows. | Public container `max-w-7xl` (1280px) with `px-6 lg:px-8`. Public sections `py-20 sm:py-28`; inside a section, title to content `mt-10 sm:mt-14`. Dashboard pages keep `max-w-6xl` and the 4px scale from `UI_DESIGN.md`. |
| The hero shows the product itself: a dashboard frame rendered from real UI, cropped at the fold, in a 1px frame. Not an illustration. | A product that can be shown is a product that exists. | Landing frames are screenshots of the real dashboard with realistic fixture data (see *Product screenshots*). No illustrations, no abstract diagrams in a hero. |
| Under the hero, one bordered row of three tabs: title, one sentence, `Explore →`. The active tab has a 2px ink top rule. | Three doors, equal weight, nothing to decode. | Feature rows are bordered grids with hairline dividers, not floating cards. Each cell is title, one sentence, optional link. |
| Logo walls are monochrome, size-matched, on a flat tint; customer logos are full-colour on their own tiles. | Third-party marks never shout over the product. | "Works with" rows use official marks at one optical size (20–24px), in brand colour or monochrome ink, with a trademark line in the footer. |
| Pricing is a specification table: a giant number, a mono unit line, bullet rows separated by hairlines, a toggle between the two ways to run, a plus/cross FAQ. | Numbers you can audit beat adjectives. | Pricing says what the customer pays their cloud provider, line by line, with the trigger for each charge. No "starting at", no tiers we do not have. |
| Docs: left navigation (240px), a 70ch content column, an "On this page" rail, search with a keyboard hint. | Readers know where they are and where everything else is. | `DocsShell` keeps the left nav and adds the right rail at `xl`. Headings are linkable. Code blocks have a title and a copy button. |
| Status chips in the product frame are 10px text in a 1px hairline pill; table rows are around 32px; SHAs and branches are mono. | Density without clutter comes from hairlines and mono, not from shrinking type. | Chips 11px, rows 36–40px, ids mono. Lists are bordered tables, never grids of cards. |
| The footer is four mono columns over a hairline, with the compliance badge and a © line. Nothing decorative. | The footer is a sitemap. | Columns, hairline, trademark note, © line. |

What we deliberately do **not** take: the yellow brand accent, the pastel section bands, the
pixel-art margin ornaments and the square corners. They are Porter's identity, not a standard.

## Principles

1. **Show the state, then the next action.** Every surface answers "what is true right now" (status,
   provider, compute, region, cost source) before it offers anything to click. One primary action per view.
2. **Say the specific thing.** "Provisioning the VPC and cluster. Usually 5 to 10 minutes." beats
   "Setting things up". Copy names the resource, the account, the number, the minute. No adjectives
   that cannot be verified, no exclamation marks, no "seamless", "powerful", "effortless".
3. **Honest about Beta and Preview.** Google Cloud, Azure and your own Kubernetes cluster are Beta: live
   and real-capable, not yet verified on a real account; simulated on demo deployments, refused elsewhere
   unless the operator opens a real path. The Docker host (VM) targets are Preview: no real runtime yet.
   The chip is on every mention, with that one-line note as its tooltip. Never describe a Beta or Preview
   target as verified on a real cloud account.
4. **Registry, not branches.** Provider names, marks, labels, compute descriptors, engines and copy come
   from `launchpad-frontend/lib/providers/*`. A component never spells a provider id. Adding a provider
   must not touch a component.
5. **Hairlines separate, air groups, shadows float.** Lists and tables are flat with 1px dividers;
   only menus, dialogs and toasts cast shadows. Sections are separated by vertical space and at most
   one hairline.
6. **Mono is for things a machine produced.** Ids, ARNs, regions, SHAs, versions, instance classes,
   costs, commands, eyebrows. Prose and labels are sans.
7. **Motion explains, once.** One orchestrated reveal per page at most; live state pulses the status
   dot and nothing else; `prefers-reduced-motion` shows the finished state.
8. **Accessible by construction.** Roles and names from `e2e/SELECTORS.md` are a contract. Every control
   is keyboard reachable with a visible ring, every colour signal has a text label, every mark has an
   accessible name or is hidden from the tree.

## Tokens

Values live in `launchpad-frontend/app/globals.css` and are explained in `docs/UI_DESIGN.md`.
Settings this file changed on top of that language:

| Token | Value | Reason |
|---|---|---|
| `--radius` | 6px (cards, dialogs); controls 5px, chips 4px | Sharper edges read as an instrument, not a template. Never mix radii in one component. |
| `.eyebrow` | Geist Mono, 12px, muted | The mono label above a title is the one typographic borrow from the reference. |
| Public container | `max-w-7xl`, `px-6 lg:px-8` | Wider measure for the landing, pricing, security and docs pages. |
| Public rhythm | sections `py-20 sm:py-28`, title to content `mt-10 sm:mt-14` | Air between sections, hairlines inside them. |

Everything else (OKLCH neutrals, the single cobalt accent, status hues, elevation, durations,
the type scale) is unchanged and documented in `UI_DESIGN.md`.

## Component rules

- **Marks.** `ProviderMark` renders the official provider mark from `adapter.mark` (path data,
  viewBox, brand fills, theme-aware ink). Sizes: 14px in dense rows, 16px beside a label, 20–24px
  in lists and headers, 32px in the wizard and on overview tiles. Marks sit on their own, never
  inside a tinted square. `aria-hidden` when the label is adjacent; `role="img"` with the provider
  label when standalone. Database engines render `adapter.databases[engine].mark` the same way;
  GitHub, Docker and Kubernetes come from `lib/providers/marks.ts` for the "works with" row. Source and sign-in marks (GitHub, GitLab, Bitbucket, Google) live in `lib/source-marks.ts` and render through `SourceMark` by id; an id with no mark gets a neutral branch icon, so a new source is data, not a component.
- **Status.** `StatusBadge` is the only way to show a lifecycle status: dot, label, pulse when in
  motion. `StatusRail` on the leading edge of a row always pairs with a badge in the same row.
- **Identity line.** `InfraMeta` is provider / compute / region, in that order, region in mono, with
  the Beta or Preview chip when it applies. Never reorder, never drop the region when it is known.
- **Tables.** Header row 36px, 12px muted labels; body rows 40px; first column is the name (medium
  weight) with its identity line under it; last column is the action or the time, right aligned.
  Sortable headers carry `aria-sort`. Search is a plain input, left of the filters.
- **Filters.** `FilterToggle`: `role=group`, `aria-pressed` buttons, optional mark and count. Counts
  are tabular mono.
- **Empty states.** What it is, why it is empty, one action. On the dotted backdrop, never a spot
  illustration.
- **Forms.** Label above control, 6px gap, hint below in 12px muted, error replaces the hint in
  destructive. Inputs are 16px on phones. The one-time onboarding command is a `CodeBlock` with a
  title and a copy button; the element is labelled "Onboarding command".
- **Code and commands.** Mono 12px, 1.6 line height, `bg-surface-1`, hairline border, title bar with
  the file or shell name, copy button. Long lines wrap; the block never scrolls horizontally on a phone.
- **Dialogs.** Title 21px, body 13px, actions right-aligned, destructive actions require typing the
  name. Focus is trapped and restored.
- **Pages.** `PageHeader`: title 26px, one-sentence description, meta badges, actions on the right.
  Breadcrumbs above the title on detail pages, built from the entity names.
- **Landing frames.** A screenshot of the real dashboard, 2× WebP under 180 KB, inside a 1px hairline
  frame with the page's `bg-surface-1` behind it, `priority` only on the hero image, `alt` that says what
  the frame shows. The light capture is shown in both themes (one request, no theme flash); the dark
  captures are kept beside it for a panel that is dark in both themes.

## Copy rules

- Sentence case everywhere, including buttons and headings.
- Lead with the noun the customer owns: "your AWS account", "your Route53 zone", "your bill".
- Numbers in figures, with units: "5 to 10 minutes", "about $72 a month", "20 builds an hour".
- Name the real resource: CodeBuild, CloudFront, ECS Fargate, EKS, Secrets Manager; on a demo
  deployment, name the service the simulation stands in for and say it is simulated.
- One idea per sentence. Cut "simply", "just", "easily", "powerful", "seamless", "robust",
  "leverage", "unlock", "supercharge" on sight.
- Links say where they go: "View script source", not "Learn more".

## Product screenshots

Landing and docs frames are rendered from the real UI, not drawn.

1. Start the fixture gateway and the production build (`launchpad-frontend/scripts/ui-review/README.md`).
2. Capture with Playwright at `deviceScaleFactor: 2`, light theme, the viewport the frame needs
   (1280×800 for the dashboard, 390×844 for a phone frame), after `networkidle`, with animations
   finished (`prefers-reduced-motion: reduce` in the context).
3. Export WebP (`cwebp -q 82 -m 6`; PNG only if WebP artefacts show), keep each under 180 KB, place in
   `launchpad-frontend/assets/product/` with the page and theme in the name, import it in
   `lib/product-images.ts` (a static import, so the served URL carries a content hash and a replaced
   image never stays stale behind the cache), and reference through
   `next/image` with explicit `width`/`height` so nothing shifts. `scripts/ui-review/product-shots.mjs`
   does the capture; `ProductFrame` (`components/landing/product-frame.tsx`) does the framing and cropping.
4. Re-capture whenever the surface in the frame changes; a stale frame is a bug.

## What to avoid

- Gradient blobs, glow, glass, grain, noise, mesh backgrounds, "aurora" heroes.
- Emoji, emoji-style icons, 3D icons, mascots, abstract isometric illustrations.
- Purple-on-white defaults, rainbow status, provider colours leaking into cards or charts.
- Card soup: grids of equally weighted cards where a table or a list would answer the question.
- Vague copy: "seamless deployments", "powerful platform", "get started in minutes" without the
  minutes, "enterprise-grade".
- Lorem-style polish: placeholder names like "Acme Corp" in production copy, fake testimonials,
  fake logos, invented metrics.
- All-caps tracking labels, centred paragraphs longer than two lines, decorative dividers.
- A second icon set, UI library or animation library. Icons are Lucide at 16px, stroke 1.75.
- Runtime loads from third-party origins. The CSP in `deploy/ec2/Caddyfile` is the allow list.
- Disabled buttons with no explanation; hidden features with no "why".

## Review checklist

1. `pnpm lint`, `npx tsc --noEmit`, `pnpm build`, `node scripts/bundle-budget.mjs` green.
2. Screenshots at 375, 768 and 1440, light and dark, for every changed page
   (`scripts/ui-review/shots.mjs`); before and after paths in the PR.
3. axe: no WCAG 2.1 AA violations on changed pages; no console errors; no CSP violations.
4. Keyboard pass: tab order, visible focus, dialogs trap and restore focus.
5. Reduced motion: the page is complete with animations off.
6. `e2e/SELECTORS.md` roles and names unchanged, or changed there and in `e2e/tests/` in the same PR.
7. No provider ids in components: `rg "'aws'|'gcp'|'azure'|'byo'" launchpad-frontend/components launchpad-frontend/app`.
8. Lighthouse budgets held (`scripts/ui-review/lighthouse-stack.sh`): accessibility 100, performance
   not below the previous run on the same route.

## Third-party marks: sources and attribution

The marks are trademarks of their owners and identify a customer's own cloud, cluster, repository
host or database engine. They are used referentially, unmodified except for size, and never
imply endorsement. The footer carries that note.

| Mark | Source | Terms |
|---|---|---|
| Amazon Web Services | AWS logo as published by Amazon (the "aws" lockup with the smile), squid ink `#232F3E` and smile orange `#FF9900`; white lettering on dark | AWS Trademark Guidelines: referential use, unaltered, with the trademark note |
| Google Cloud | The four-colour Google Cloud icon from Google's brand resources (`#EA4335`, `#4285F4`, `#34A853`, `#FBBC05`) | Google Brand Resource Center: unmodified, clear space, trademark note |
| Microsoft Azure | The Azure icon from Microsoft's Azure architecture icon set | Microsoft permits use in diagrams, training materials and documentation, unaltered |
| Kubernetes | `simple-icons` `kubernetes`, `#326CE5` | Kubernetes brand guidelines (Linux Foundation) |
| GitHub | `simple-icons` `github`, rendered in `currentColor` | GitHub Logos and Usage: the mark alone, not combined with other marks |
| GitLab | `simple-icons` `gitlab`, `#FC6D26` | GitLab trademark guidelines: the mark alone, referential use |
| Bitbucket | `simple-icons` `bitbucket`, `#2684FF` | Atlassian brand guidelines: referential use, unaltered |
| Google (sign-in) | Google's four-colour "G" from its sign-in branding guidelines (`#4285F4`, `#34A853`, `#FBBC05`, `#EA4335`) | Google Identity branding guidelines: unmodified, beside the words "Continue with Google" |
| Docker | `simple-icons` `docker`, brand blue | Docker Brand Guidelines |
| PostgreSQL | `simple-icons` `postgresql`, `#4169E1` | PostgreSQL Community Association trademark policy |
| MySQL | `simple-icons` `mysql`, `#4479A1` | Oracle trademark guidelines |
| Redis | `simple-icons` `redis`, `#FF4438` | Redis trademark guidelines (referential use) |
| MongoDB | `simple-icons` `mongodb`, `#47A248` | MongoDB trademark usage guidelines |

The `simple-icons` package is CC0; the marks inside it keep their owners' rights, as its
`DISCLAIMER.md` says. Path data lives in `launchpad-frontend/lib/providers/marks.ts` with the
source noted beside each entry; nothing is loaded from a third-party origin at runtime.
