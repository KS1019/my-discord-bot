import test from 'node:test';
import assert from 'node:assert/strict';
import { fixtureDB } from './fixtures.js';
import { readCatalog, selectArticles, safeLink } from '../src/catalog.js';

const db = await fixtureDB();
const articles = readCatalog(db);
const ids = (filters) => selectArticles(articles, filters).map(a => a.id);

test('SQLite is read-only, newest first; undated and untagged items remain accessible', () => {
  assert.throws(() => db.run('DELETE FROM articles'), /readonly/);
  assert.deepEqual(ids({}), [15, 10, 20]);
  assert.deepEqual(articles.at(-1).tags, []);
  assert.deepEqual(articles[0].tags, ['CI/CD', 'Swift']);
  db.close();
});

test('untrusted links cannot launch script, resolve relative to Pages, or carry credentials', () => {
  for (const url of ['javascript:alert(1)', 'file:/etc/hosts', '//example.org', 'http://me:secret@example.org']) {
    assert.equal(safeLink(url), null);
  }
  assert.equal(safeLink('https://example.org/post'), 'https://example.org/post');
});

test('literal keyword AND across fields; NFKC and mixed Japanese/English case', () => {
  assert.deepEqual(ids({ query: 'ＳＷＩＦＴ   自動化' }), [15]);
  assert.deepEqual(ids({ query: 'engineering vm' }), [10]);
  assert.deepEqual(ids({ query: '%' }), [15]);
  assert.deepEqual(ids({ query: "' OR 1=1 --" }), []);
  assert.deepEqual(ids({ query: 'メモリ管理' }), []);
});

test('publisher tags, feeds and text provenance can be combined', () => {
  assert.deepEqual(ids({ tag: 'Swift' }), [15, 10]);
  assert.deepEqual(ids({ tag: 'Swift', source: 'Mobile' }), [15]);
  assert.deepEqual(ids({ tag: 'Swift', bodyOnly: true }), [10]);
  assert.deepEqual(ids({ tag: 'CI/CD', bodyOnly: true }), []);
});

test('semantic mode ignores literal terms, ranks only scored IDs, retains active filters', () => {
  const scores = new Map([[10, 1], [15, 0.6], [800, 0.95]]);
  assert.deepEqual(ids({ scores, query: 'メモリ管理' }), [10, 15]);
  assert.deepEqual(ids({ scores, query: 'メモリ管理', source: 'Mobile' }), [15]);
  assert.deepEqual(ids({ scores: new Map() }), []);
  assert.deepEqual(ids({}), [15, 10, 20]);
});
