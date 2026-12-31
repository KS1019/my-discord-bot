import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { fixtureDB } from './fixtures.js';
import * as catalog from '../src/catalog.js';

test('Pages CLI indexes Japanese lemmas and technical identifiers without word order or raw terms', async () => {
  const input = JSON.stringify({
    salt: '01'.repeat(16),
    documents: [
      'メモリの消費を減らした。 HTTP_408 C++ CI/CD',
      'ｃ＋＋ 消費 メモリ 減らす ＨＴＴＰ＿４０８ ci/cd メモリ',
      'メモリを増やした。 HTTP 408 C CI CD',
    ],
  });
  const run = spawnSync(process.execPath, [
    fileURLToPath(new URL('../../scripts/pages/lexical.mjs', import.meta.url)),
  ], { input, encoding: 'utf8' });
  assert.equal(run.status, 0, run.stderr);
  const [a, b, c] = JSON.parse(run.stdout);
  assert.equal(a.length, 6);
  assert.deepEqual(a, b);
  assert.equal(a.filter(hash => c.includes(hash)).length, 1, 'only メモリ is shared');
  assert.ok(a.every(hash => /^[a-f0-9]{32}$/.test(hash)));
});

test('older Pages snapshots retain literal search without the keyword table', async () => {
  const db = await fixtureDB();
  const articles = catalog.readCatalog(db);
  assert.equal(catalog.readTerms(db, articles), null);
  db.close();
  assert.deepEqual(catalog.selectArticles(articles, {query: 'vm'}).map(a => a.id), [10]);
});
