export type DocLink = { href: string; title: string; summary: string };

export const DOCS: DocLink[] = [
  { href: '/docs', title: 'Overview', summary: 'What Launchpad does and where to start.' },
  { href: '/docs/quickstart', title: 'Quickstart', summary: 'Sign in, connect an AWS account, deploy an app and turn on auto-deploy.' },
  { href: '/docs/concepts', title: 'Concepts', summary: 'What runs in your account, what Launchpad holds, keyless trust, builds, URLs, costs and leaving.' },
  { href: '/docs/roles', title: 'Roles and permissions', summary: 'What owners, admins, developers and viewers can do.' },
  { href: '/docs/troubleshooting', title: 'Troubleshooting', summary: 'The errors you can hit, what causes them and how to fix them.' },
];

export const SECURITY_LINK = { href: '/security', title: 'Security & permissions' } as const;

export type RouteHelp = { href: string; title: string };

/** Docs page for a dashboard route, most specific prefix first. Used by the shell's help affordance. */
const ROUTE_HELP: readonly { test: RegExp; help: RouteHelp }[] = [
  { test: /^\/dashboard\/infrastructures\/new/, help: { href: '/docs/quickstart#add-account', title: 'Connecting a cloud account' } },
  { test: /^\/dashboard\/applications\/new/, help: { href: '/docs/quickstart#deploy', title: 'Deploying an application' } },
  { test: /^\/dashboard\/infrastructures\/[^/]+/, help: { href: '/docs/concepts#infrastructure', title: 'What an infrastructure is' } },
  { test: /^\/dashboard\/applications\/[^/]+/, help: { href: '/docs/troubleshooting#builds', title: 'Builds, deploys and their errors' } },
  { test: /^\/dashboard\/organizations\//, help: { href: '/docs/roles', title: 'Roles and permissions' } },
  { test: /^\/dashboard\/settings/, help: { href: '/docs/concepts#organizations', title: 'Organizations and settings' } },
  { test: /^\/dashboard\/infrastructures/, help: { href: '/docs/concepts#infrastructure', title: 'Infrastructures' } },
  { test: /^\/dashboard\/applications/, help: { href: '/docs/concepts#applications', title: 'Applications' } },
  { test: /^\/dashboard/, help: { href: '/docs/quickstart', title: 'Quickstart' } },
];

export function routeHelp(pathname: string): RouteHelp {
  return ROUTE_HELP.find((r) => r.test.test(pathname))?.help ?? { href: '/docs', title: 'Docs' };
}
