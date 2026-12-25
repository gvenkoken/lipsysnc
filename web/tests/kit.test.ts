import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
// @ts-expect-error: yardımcı betik düz JavaScript'tir
import { plan } from '../../scripts/avatar-kit.mjs';

// avatar_kit/ başka projelere taşınan kopyadır; kaynak değişip kopya yenilenmediyse bu test uyarır.
test('avatar_kit web kaynaklarıyla aynıdır (npm run avatar-kit)', () => {
  const text = (file: string) => fs.readFileSync(file, 'utf8').replaceAll('\r\n', '\n');
  const stale = (plan() as [string, string][]).filter(([from, to]) => !fs.existsSync(to) || (from.endsWith('.ts') || from.endsWith('.json') ? text(from) !== text(to) : !fs.readFileSync(from).equals(fs.readFileSync(to))));
  assert.deepEqual(stale.map(([from]) => from), []);
});
