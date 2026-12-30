import type { SourceConnect } from '@/lib/source-providers';

export const TOKEN_NAME = 'Launchpad';
export const SUGGESTED_EXPIRY_DAYS = 90;

type StepKey = 'open' | 'name' | 'scopes' | 'copy' | 'paste' | 'plain';

interface HowToData {
  linkLabel: string;
  /** Appended to the server address (self-managed). Null: the catalog's own token page is used as is. */
  pagePath: string | null;
  /** `{link}` becomes the link to the token page. */
  steps: { key: StepKey; text: string }[];
  scopes: { name: string; why: string }[];
  readOnly: string;
  also: string;
}

// Written from the providers' own documentation, fetched 2026-12-30:
// GitLab: docs.gitlab.com/user/profile/personal_access_tokens and /security/tokens/access_token_scopes.
// Bitbucket Cloud: support.atlassian.com/bitbucket-cloud/docs/create-an-api-token, /api-token-permissions, /using-api-tokens.
// A provider with no entry here gets generic steps built from what the catalog says (`connect`).
const HOWTO: Record<string, HowToData> = {
  gitlab: {
    linkLabel: 'your GitLab access tokens page',
    pagePath: '/-/user_settings/personal_access_tokens',
    steps: [
      { key: 'open', text: 'Open {link}. Or: your avatar, Edit profile, Access, Personal access tokens.' },
      { key: 'plain', text: 'Select Generate token, then Legacy token. Do not use Generate fine-grained token: Launchpad reads a token\'s scopes, which only a legacy token has.' },
      { key: 'name', text: `Name it ${TOKEN_NAME}. Set an expiry date: ${SUGGESTED_EXPIRY_DAYS} days is a reasonable start, and GitLab allows up to 365.` },
      { key: 'scopes', text: 'Tick these scopes:' },
      { key: 'copy', text: 'Create the token and copy it. GitLab shows it once.' },
      { key: 'paste', text: 'Paste it in the field below.' },
    ],
    scopes: [{ name: 'api', why: 'deploys, merge request comments and registering the push webhook' }],
    readOnly: 'To list and build only, read_api and read_repository are enough. Launchpad then cannot comment on merge requests, and you add the webhook by hand.',
    also: '',
  },
  bitbucket: {
    linkLabel: 'the Atlassian API tokens page',
    pagePath: null,
    steps: [
      { key: 'open', text: 'Open {link} and sign in with the Atlassian account that owns your Bitbucket workspace. This is an Atlassian page, not Bitbucket\'s own Account settings: its Security menu has no API tokens, and App authorizations is not the right page.' },
            { key: 'name', text: `Name it ${TOKEN_NAME} and set an expiry date (${SUGGESTED_EXPIRY_DAYS} days is a reasonable start; Atlassian allows 1 to 365). Select Create API token with scopes, then Next.` },
      { key: 'plain', text: 'Choose Bitbucket as the app, then Next.' },
      { key: 'scopes', text: 'Tick these scopes, then Next. Scopes do not imply each other, so tick each one:' },
      { key: 'copy', text: 'Review, select Create token and copy the token. Atlassian shows it once.' },
      { key: 'paste', text: 'Paste it below, and put your Atlassian account email in the email field: an API token signs in with that email and the token.' },
    ],
    scopes: [
      { name: 'read:repository:bitbucket', why: 'list and read your repositories' },
      { name: 'read:pullrequest:bitbucket', why: 'read pull requests' },
      { name: 'write:pullrequest:bitbucket', why: 'comment on pull requests' },
      { name: 'read:webhook:bitbucket', why: 'see the push webhook' },
      { name: 'write:webhook:bitbucket', why: 'register the push webhook' },
    ],
    readOnly: 'To list and build only, read:repository:bitbucket is enough. Pushes then do not deploy until you add the webhook by hand.',
    also: 'To limit access to one repository, a repository access token also works: in the repository, Settings, Security, Access tokens, Create access token. Paste it alone and leave the email blank. It cannot list repositories across a workspace, so pick the repository by pasting its URL. Workspace access tokens need the Premium plan.',
  },
};

export interface HowTo {
  link: { href: string; label: string };
  steps: { n: number; before: string; after: string; hasLink: boolean; scopes: boolean }[];
  scopes: { name: string; why: string }[];
  readOnly: string;
  also: string;
  safety: string;
  stepOf: (key: StepKey) => number | null;
}

/** https origin of what the person typed, or null while it is blank or not an https address. */
export function serverOrigin(typed: string): string | null {
  try {
    const url = new URL(typed.trim());
    return url.protocol === 'https:' && !url.username ? url.origin : null;
  } catch {
    return null;
  }
}

function genericData(connect: SourceConnect): HowToData {
  return {
    linkLabel: 'the token page',
    pagePath: null,
    steps: [
      { key: 'open', text: 'Open {link}.' },
      { key: 'name', text: `Create a token named ${TOKEN_NAME}, with an expiry date (${SUGGESTED_EXPIRY_DAYS} days is a reasonable start).` },
      { key: 'scopes', text: 'Give it these permissions:' },
      { key: 'copy', text: 'Copy the token. It is usually shown once.' },
      { key: 'paste', text: 'Paste it in the field below.' },
    ],
    scopes: connect.scopes.map((name) => ({ name, why: '' })),
    readOnly: '',
    also: '',
  };
}

/** The numbered how-to for one source, resolved against the server address typed in the form. */
export function howToFor(id: string, label: string, connect: SourceConnect, typedBase: string): HowTo {
  const data = HOWTO[id] ?? genericData(connect);
  const origin = connect.supports_base_url ? (serverOrigin(typedBase) ?? connect.default_base_url) : null;
  const href = data.pagePath && origin ? `${origin.replace(/\/$/, '')}${data.pagePath}` : connect.token_url;
  const steps = data.steps.map((s, i) => {
    const [before, after = ''] = s.text.split('{link}');
    return { n: i + 1, before, after, hasLink: s.text.includes('{link}'), scopes: s.key === 'scopes' };
  });
  return {
    link: { href, label: data.linkLabel },
    steps,
    scopes: data.scopes,
    readOnly: data.readOnly,
    also: data.also,
    safety: `Launchpad seals the token at rest and never shows it again. You can revoke it at ${label} at any time.`,
    stepOf: (key) => data.steps.findIndex((s) => s.key === key) + 1 || null,
  };
}

/**
 * What to show when connecting fails: the step to go back to, from the server's error code. The
 * server's own sentence follows when it adds something the person needs (the scopes the token has).
 */
export function connectFailure(id: string, label: string, connect: SourceConnect, code: string | undefined, serverMessage: string): string {
  const how = howToFor(id, label, connect, '');
  const at = (key: StepKey) => {
    const n = how.stepOf(key);
    return n ? `step ${n}` : 'the steps above';
  };
  switch (code) {
    case 'missing_scopes':
      return `This token cannot do what Launchpad needs. Go back to ${at('scopes')}: tick every scope listed, create a new token and paste that one. ${serverMessage}`.trim();
    case 'invalid_token':
      return `${label} refused this token. Check that you copied all of it (${at('copy')}), that it has not expired (${at('name')})${connect.supports_base_url ? `, and for a server you run that the address is the one you open ${label} at (${at('open')})` : ''}${connect.username_label ? `, and that the email field holds your account email (${at('paste')})` : ''}.`;
    case 'base_url_not_allowed':
      return `Launchpad cannot use that server address. Use the https address you open ${label} at, with no path, on a public host (${at('open')}).`;
    default:
      return serverMessage;
  }
}
