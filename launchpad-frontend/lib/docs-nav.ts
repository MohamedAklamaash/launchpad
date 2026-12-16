export type DocLink = { href: string; title: string; summary: string };

export const DOCS: DocLink[] = [
  { href: '/docs', title: 'Overview', summary: 'What Launchpad does and where to start.' },
  { href: '/docs/quickstart', title: 'Quickstart', summary: 'Sign in, connect an AWS account, deploy an app and turn on auto-deploy.' },
  { href: '/docs/concepts', title: 'Concepts', summary: 'What runs in your account, what Launchpad holds, keyless trust, builds, URLs, costs and leaving.' },
  { href: '/docs/roles', title: 'Roles and permissions', summary: 'What owners, admins, developers and viewers can do.' },
  { href: '/docs/troubleshooting', title: 'Troubleshooting', summary: 'The errors you can hit, what causes them and how to fix them.' },
];

export const SECURITY_LINK = { href: '/security', title: 'Security & permissions' } as const;
