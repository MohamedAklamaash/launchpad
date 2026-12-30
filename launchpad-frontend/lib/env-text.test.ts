import assert from 'node:assert/strict';
import { test } from 'node:test';
import { envPayload, isSecretKey, mergeEnvRows, parseEnvText, withNeededRows } from './env-text.ts';

test('reads plain, exported, quoted and commented lines', () => {
  const rows = parseEnvText([
    '# database',
    'export DATABASE_URL="postgres://u:p@h/db"',
    "API_BASE='https://x.test/a b'",
    'PORT=3000 # the port',
    'EMPTY=',
    'HASH_IN_VALUE=abc#def',
    '',
    'not a line',
    '1BAD=x',
  ].join('\n'));
  assert.deepEqual(rows, [
    ['DATABASE_URL', 'postgres://u:p@h/db'],
    ['API_BASE', 'https://x.test/a b'],
    ['PORT', '3000'],
    ['EMPTY', ''],
    ['HASH_IN_VALUE', 'abc#def'],
  ]);
});

test('double quotes unescape and may span lines; single quotes stay literal', () => {
  const rows = parseEnvText('KEY="line1\nline2"\nESC="a\\nb"\nLIT=\'a\\nb\'\nAFTER=1\r\n');
  assert.deepEqual(rows, [['KEY', 'line1\nline2'], ['ESC', 'a\nb'], ['LIT', 'a\\nb'], ['AFTER', '1']]);
});

test('Windows line endings and a byte order mark are tolerated', () => {
  assert.deepEqual(parseEnvText('﻿A=1\r\nB="2"\r\n'), [['A', '1'], ['B', '2']]);
});

test('merging replaces a key in place of its old value and appends new ones', () => {
  assert.deepEqual(mergeEnvRows([['A', '1'], ['B', '2']], [['B', '3'], ['C', '4']]), [['A', '1'], ['B', '3'], ['C', '4']]);
});

test('needed keys become empty rows without duplicating what is there', () => {
  assert.deepEqual(withNeededRows([['A', '1'], ['', '']], ['A', 'B']), [['A', '1'], ['B', '']]);
});

test('an empty needed row is not sent', () => {
  assert.deepEqual(envPayload([['A', '1'], ['B', ''], ['', 'x']]), { A: '1' });
});

test('secret-looking names are masked, plain settings are not', () => {
  for (const k of ['SESSION_SECRET', 'STRIPE_API_KEY', 'DATABASE_URL', 'GITHUB_TOKEN', 'DB_PASSWORD', 'SIGNING_KEY']) assert.equal(isSecretKey(k), true, k);
  for (const k of ['NODE_ENV', 'PORT', 'PUBLIC_URL', 'LOG_LEVEL']) assert.equal(isSecretKey(k), false, k);
});
