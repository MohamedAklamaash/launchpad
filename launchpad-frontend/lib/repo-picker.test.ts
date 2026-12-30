import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cappedSources, countBySource, relativeTime, SOURCE_LIST_CAP, splitFullName, visibleRepos } from './repo-picker.ts';

const repo = (full_name: string, source = 'github', description = '') => ({
  full_name,
  html_url: `https://${source}.example/${full_name}`,
  default_branch: 'main',
  private: false,
  description,
  pushed_at: null,
  source,
  source_label: source,
});

const base = { query: '', only: null, recents: [] as string[], fromSearch: [] };

test('without recents the list is alphabetical across sources', () => {
  const repos = [repo('zed/api'), repo('acme/web', 'gitlab'), repo('acme/api', 'bitbucket')];
  assert.deepEqual(visibleRepos({ ...base, repos }).map((r) => r.full_name), ['acme/api', 'acme/web', 'zed/api']);
});

test('the repositories picked before come first, newest pick first, then the rest by name', () => {
  const repos = [repo('a/one'), repo('b/two'), repo('c/three'), repo('d/four')];
  const recents = [repos[2].html_url, repos[3].html_url];
  assert.deepEqual(visibleRepos({ ...base, repos, recents }).map((r) => r.full_name), ['c/three', 'd/four', 'a/one', 'b/two']);
});

test('typing filters the first fetch on the client by name or description, ignoring case', () => {
  const repos = [repo('acme/web', 'github', 'The storefront'), repo('acme/api'), repo('other/tool')];
  assert.deepEqual(visibleRepos({ ...base, repos, query: 'ACME' }).map((r) => r.full_name), ['acme/api', 'acme/web']);
  assert.deepEqual(visibleRepos({ ...base, repos, query: 'storefront' }).map((r) => r.full_name), ['acme/web']);
  assert.deepEqual(visibleRepos({ ...base, repos, query: 'nothing' }), []);
});

test('the source filter narrows the list and a source search adds repositories without duplicating', () => {
  const repos = [repo('acme/web', 'gitlab'), repo('acme/api', 'github')];
  const found = [repo('acme/web', 'gitlab'), repo('acme/deep-in-the-list', 'gitlab')];
  const shown = visibleRepos({ ...base, repos, query: 'acme', only: 'gitlab', fromSearch: found });
  assert.deepEqual(shown.map((r) => r.full_name), ['acme/deep-in-the-list', 'acme/web']);
});

test('only a source that filled the cap needs its own search', () => {
  const full = Array.from({ length: SOURCE_LIST_CAP }, (_, i) => repo(`o/r${i}`, 'gitlab'));
  const repos = [...full, repo('o/small', 'github')];
  assert.deepEqual(cappedSources(repos), ['gitlab']);
  assert.equal(countBySource(repos).get('gitlab'), SOURCE_LIST_CAP);
  assert.equal(countBySource(repos).get('github'), 1);
});

test('times read as the rows show them', () => {
  const now = Date.parse('2026-12-30T12:00:00Z');
  assert.equal(relativeTime('2026-12-30T01:00:00Z', now), 'today');
  assert.equal(relativeTime('2026-12-29T01:00:00Z', now), 'yesterday');
  assert.equal(relativeTime('2026-12-20T12:00:00Z', now), '10 days ago');
  assert.equal(relativeTime('2026-08-01T12:00:00Z', now), '5 mo ago');
  assert.equal(relativeTime(null, now), '');
  assert.equal(relativeTime('garbage', now), '');
});

test('the owner half keeps its slash so the row can dim it', () => {
  assert.deepEqual(splitFullName('group/sub/project'), { owner: 'group/sub/', name: 'project' });
  assert.deepEqual(splitFullName('solo'), { owner: '', name: 'solo' });
});
