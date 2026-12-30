import assert from 'node:assert/strict';
import { test } from 'node:test';
import { filterBySource, sourceChoices } from './repo-listing.ts';

const repo = (full_name: string, source?: string, source_label?: string) => ({
  full_name,
  html_url: `https://x/${full_name}`,
  default_branch: 'main',
  private: false,
  description: '',
  pushed_at: null,
  source,
  source_label,
});

test('two connected sources give two choices and filtering keeps only that source', () => {
  const repos = [repo('a/one', 'github', 'GitHub'), repo('b/two', 'gitlab', 'GitLab'), repo('c/three', 'gitlab', 'GitLab')];
  assert.deepEqual(sourceChoices(repos, []), [
    { id: 'github', label: 'GitHub' },
    { id: 'gitlab', label: 'GitLab' },
  ]);
  assert.deepEqual(filterBySource(repos, 'gitlab').map((r) => r.full_name), ['b/two', 'c/three']);
  assert.equal(filterBySource(repos, null).length, 3);
});

test('a failing source is still a choice, so its error row and filter stay visible', () => {
  const choices = sourceChoices(
    [repo('b/two', 'gitlab', 'GitLab')],
    [{ source: 'github', source_label: 'GitHub', base_url: null, code: 'github_rate_limited', error: 'rate limited' }],
  );
  assert.deepEqual(choices.map((c) => c.id), ['gitlab', 'github']);
});

test('repositories without a source produce no choices', () => {
  assert.deepEqual(sourceChoices([repo('a/one')], []), []);
});
