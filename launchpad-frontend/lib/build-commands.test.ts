import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  EMPTY_COMMANDS,
  NOT_ONE_LINE,
  TOO_LONG,
  commandProblem,
  commandsValid,
  createCommandPayload,
  editField,
  methodFor,
  placeholderFor,
  runLineText,
  updateCommandPayload,
  visibleFields,
  whatRuns,
} from './build-commands.ts';

test('a command over 255 characters or with a line break is refused with the fix', () => {
  assert.equal(commandProblem('node server.js'), null);
  assert.equal(commandProblem(''), null);
  assert.equal(commandProblem('x'.repeat(255)), null);
  assert.equal(commandProblem('x'.repeat(256)), TOO_LONG);
  assert.equal(commandProblem('npm ci\nnpm run build'), NOT_ONE_LINE);
  assert.equal(commandProblem('npm\tci'), NOT_ONE_LINE);
  assert.equal(commandsValid({ ...EMPTY_COMMANDS, start: 'x'.repeat(300) }), false);
});

test('a Dockerfile build shows only the start command and says it replaces the CMD', () => {
  const ctx = { method: 'dockerfile' as const, overridable: ['install', 'build', 'start'] };
  assert.deepEqual(visibleFields(ctx), ['start']);
  const [line] = whatRuns(ctx, EMPTY_COMMANDS);
  assert.equal(runLineText(line), "Start: the image's own CMD (its ENTRYPOINT is kept) (default)");
  assert.equal(runLineText(whatRuns(ctx, { ...EMPTY_COMMANDS, start: 'node "a b.js"' })[0]), 'Start: node "a b.js" (your command)');
});

test('buildpacks show what the detected stack honours: Node three fields, Python only start', () => {
  const node = { method: 'buildpacks' as const, overridable: ['install', 'build', 'start'], commands: { install: 'npm ci', build: 'npm run build', start: 'node server.js' } };
  assert.deepEqual(visibleFields(node), ['install', 'build', 'start']);
  assert.deepEqual(whatRuns(node, { ...EMPTY_COMMANDS, start: 'node api.js' }).map(runLineText), [
    'Install: npm ci (detected)',
    'Build: npm run build (detected)',
    'Start: node api.js (your command)',
  ]);
  const python = { method: 'buildpacks' as const, overridable: ['start'], commands: { install: '', build: '', start: 'gunicorn app:app' } };
  assert.deepEqual(visibleFields(python), ['start']);
  assert.equal(placeholderFor('start', python), 'gunicorn app:app');
  assert.equal(placeholderFor('install', python), 'npm ci');
});

test('with no inspection every field is offered and unknown steps say the buildpack decides', () => {
  const ctx = { method: 'auto' as const };
  assert.deepEqual(visibleFields(ctx), ['install', 'build', 'start']);
  assert.equal(runLineText(whatRuns(ctx, EMPTY_COMMANDS)[0]), "Install: the buildpack's own (default)");
});

test('the method follows the strategy, the platform flag and whether a Dockerfile exists', () => {
  assert.equal(methodFor(false, false, 'auto'), 'dockerfile');
  assert.equal(methodFor(false, true, 'dockerfile'), 'dockerfile');
  assert.equal(methodFor(true, true, 'buildpacks'), 'buildpacks');
  assert.equal(methodFor(true, true, 'auto'), 'dockerfile');
  assert.equal(methodFor(false, true, 'auto'), 'buildpacks');
  assert.equal(methodFor(null, true, 'auto'), 'auto');
});

test('create sends only typed values; update sends changes and lets an empty value clear', () => {
  const typed = { install: ' ', build: '', start: ' node server.js ' };
  assert.deepEqual(createCommandPayload(typed, ['install', 'build', 'start']), { start_command: 'node server.js' });
  assert.deepEqual(createCommandPayload(typed, ['install']), {});
  assert.deepEqual(updateCommandPayload({ install: 'npm ci', build: '', start: 'a' }, { install: '', build: 'npm run b', start: 'a' }), { install_command: '', build_command: 'npm run b' });
});

test('a deep link names its field as start_command, start or edit-start-command', () => {
  assert.equal(editField('start_command'), 'start');
  assert.equal(editField('#edit-start-command'), 'start');
  assert.equal(editField('build'), 'build');
  assert.equal(editField('port'), null);
  assert.equal(editField(null), null);
});
