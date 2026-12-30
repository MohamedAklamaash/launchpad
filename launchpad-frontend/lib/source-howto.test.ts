import assert from 'node:assert/strict';
import { test } from 'node:test';
import { connectFailure, howToFor, serverOrigin } from './source-howto.ts';
import type { SourceConnect } from './source-providers.ts';

const gitlab: SourceConnect = {
  token_label: 'Access token', token_url: 'https://gitlab.com/-/user_settings/personal_access_tokens',
  scopes: ['read_api', 'read_repository'], supports_base_url: true, default_base_url: 'https://gitlab.com', username_label: null, help: '',
};
const bitbucket: SourceConnect = {
  token_label: 'Access token or API token', token_url: 'https://id.atlassian.com/manage-profile/security/api-tokens',
  scopes: ['read:repository:bitbucket'], supports_base_url: false, default_base_url: null, username_label: 'Atlassian account email', help: '',
};
const other: SourceConnect = { ...bitbucket, token_url: 'https://git.example.org/tokens', scopes: ['repo', 'hooks'] };

test('GitLab points at the token page of the server typed, and at gitlab.com while it is blank or not https', () => {
  assert.equal(howToFor('gitlab', 'GitLab', gitlab, '').link.href, 'https://gitlab.com/-/user_settings/personal_access_tokens');
  assert.equal(howToFor('gitlab', 'GitLab', gitlab, 'https://git.example.com/').link.href, 'https://git.example.com/-/user_settings/personal_access_tokens');
  assert.equal(howToFor('gitlab', 'GitLab', gitlab, 'http://git.example.com').link.href, 'https://gitlab.com/-/user_settings/personal_access_tokens');
  assert.equal(serverOrigin('https://user:pw@git.example.com'), null);
});

test('GitLab asks for api and names the read-only alternative; Bitbucket lists each scope the docs say do not imply each other', () => {
  const gl = howToFor('gitlab', 'GitLab', gitlab, '');
  assert.deepEqual(gl.scopes.map((s) => s.name), ['api']);
  assert.match(gl.readOnly, /read_api and read_repository/);
  const bb = howToFor('bitbucket', 'Bitbucket', bitbucket, '');
  assert.deepEqual(bb.scopes.map((s) => s.name), [
    'read:repository:bitbucket', 'read:pullrequest:bitbucket', 'write:pullrequest:bitbucket', 'read:webhook:bitbucket', 'write:webhook:bitbucket',
  ]);
  assert.equal(bb.link.href, bitbucket.token_url);
});

test('every how-to ends with the token name, where it is shown once and where to paste it', () => {
  for (const [id, label, c] of [['gitlab', 'GitLab', gitlab], ['bitbucket', 'Bitbucket', bitbucket]] as const) {
    const text = howToFor(id, label, c, '').steps.map((s) => s.before + s.after).join(' ');
    assert.match(text, /Name it Launchpad/);
    assert.match(text, /expiry/i);
    assert.match(text, /shows it once/);
    assert.match(text, /Paste it/);
  }
  assert.match(howToFor('gitlab', 'GitLab', gitlab, '').safety, /seals the token at rest.*revoke it at GitLab at any time/);
});

test('a source with no entry gets generic steps from its catalog data', () => {
  const how = howToFor('gitea', 'Gitea', other, '');
  assert.deepEqual(how.scopes.map((s) => s.name), ['repo', 'hooks']);
  assert.equal(how.link.href, 'https://git.example.org/tokens');
  assert.equal(how.steps[0].hasLink, true);
  assert.match(how.steps.at(-1)!.before, /Paste it/);
});

test('each failure points back at the step that fixes it', () => {
  const missing = connectFailure('gitlab', 'GitLab', gitlab, 'missing_scopes', 'It has: read_api.');
  assert.match(missing, /Go back to step 4/);
  assert.match(missing, /It has: read_api\./);
  const refused = connectFailure('gitlab', 'GitLab', gitlab, 'invalid_token', 'x');
  assert.match(refused, /copied all of it \(step 5\)/);
  assert.match(refused, /not expired \(step 3\)|has not expired \(step 3\)/);
  assert.match(refused, /address is the one you open GitLab at \(step 1\)/);
  assert.match(connectFailure('gitlab', 'GitLab', gitlab, 'base_url_not_allowed', 'x'), /https address you open GitLab at.*step 1/);
  const bb = connectFailure('bitbucket', 'Bitbucket', bitbucket, 'invalid_token', 'x');
  assert.doesNotMatch(bb, /address is the one/);
  assert.match(bb, /email field holds your account email \(step 6\)/);
  assert.match(connectFailure('bitbucket', 'Bitbucket', bitbucket, 'missing_scopes', ''), /step 4/);
  assert.equal(connectFailure('gitlab', 'GitLab', gitlab, 'source_error', 'GitLab returned status 500'), 'GitLab returned status 500');
});

test('GitLab sends people to the legacy token form, Bitbucket away from App authorizations', () => {
  const gl = howToFor('gitlab', 'GitLab', gitlab, '').steps.map((s) => s.before).join(' ');
  assert.match(gl, /Generate token, then Legacy token\. Do not use Generate fine-grained token/);
  const bb = howToFor('bitbucket', 'Bitbucket', bitbucket, '');
  assert.match(bb.steps[0].after, /not Bitbucket's own Account settings: its Security menu has no API tokens, and App authorizations is not the right page/);
  assert.match(bb.steps.at(-1)!.before, /email and the token/);
  assert.match(bb.also, /Settings, Security, Access tokens/);
  assert.match(bb.also, /Premium/);
});
