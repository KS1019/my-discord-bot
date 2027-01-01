import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createReadStream } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { fixtureDB, manifest, vectors } from './fixtures.js';
import { checksum } from '../src/semantic.js';

const root = 'https://example.test/my-discord-bot/';
const cache = process.env.HF_CACHE;

async function passageVectors(index) {
  const { pipeline } = await import('@huggingface/transformers');
  const embed = await pipeline('feature-extraction', index.model, {
    revision: index.revision, dtype: index.dtype, cache_dir: cache, local_files_only: true,
  });
  try {
    const rows = await embed([
      'passage: Inside the runtime',
      'passage: Swift package distribution and CI',
      'passage: A garbage collector automatically frees memory by finding objects no longer reachable from the program.',
      'passage: A short history of baking bread.',
    ], { pooling: 'mean', normalize: true });
    return rows.data;
  } finally {
    await embed.dispose();
  }
}

test('built Pages subpath: mobile/desktop, tags, local keywords, worker & fallback', async (t) => {
  const db = await fixtureDB();
  // Known term memberships for the non-public text "メモリの消費を減らした。 HTTP_408".
  // Independent from the builder, to catch divergence in the worker or digest format.
  const salt = '01'.repeat(16);
  db.run('CREATE TABLE lexical_meta (salt TEXT); CREATE TABLE article_terms (article_id INTEGER, digest BLOB)');
  db.run('INSERT INTO lexical_meta VALUES (?)', [salt]);
  for (const term of ['メモリ', '消費', '減らす', 'http_408']) {
    const digest = await checksum(new TextEncoder().encode(salt + ':' + term));
    db.run('INSERT INTO article_terms VALUES (10, ?)', [Buffer.from(digest.slice(0, 32), 'hex')]);
  }
  let sqlite = Buffer.from(db.export());
  db.close();
  const index = { ...manifest, articles_sha256: await checksum(sqlite), vectors_sha256: await checksum(vectors) };
  const remote = 'https://huggingface.co/' + index.model + '/resolve/' + index.revision + '/';
  let real;
  let blockDictionary = false;
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 375, height: 810 } });
  const urls = [];
  // Keep the test offline. A model request fails after the user explicitly opts in.
  await context.route('**/*', async (route) => {
    assert.equal(route.request().method(), 'GET');
    assert.equal(route.request().postData(), null);
    const url = route.request().url();
    urls.push(url);
    if (!url.startsWith(root)) return route.abort();
    const name = url.slice(root.length);
    if (blockDictionary && name.startsWith('assets/lindera_wasm_bg-')) return route.abort();
    if (name === 'data/articles.sqlite') return route.fulfill({ body: sqlite });
    if (name === 'data/semantic.json') return route.fulfill({ json: index });
    if (name === 'data/vectors.f32') return route.fulfill({ body: Buffer.from((real || vectors).buffer) });
    if (name && !name.startsWith('assets/')) return route.abort();
    return route.fulfill({ path: fileURLToPath(new URL('../dist/' + (name || 'index.html'), import.meta.url)) });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto(root);
  const links = page.locator('article a');
  await links.first().waitFor();
  assert.equal(await links.count(), 3);
  assert.equal(await links.last().textContent(), '<script>alert(1)</script>');
  assert.equal(await page.locator('article script').count(), 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375);
  const query = page.getByRole('searchbox');
  await query.fill('ＨＴＴＰ＿４０８');
  await page.getByText(/「検索」で本文・RSS も探せます/).waitFor();
  assert.equal(await links.count(), 0);
  await query.press('Enter');
  await links.first().waitFor();
  assert.equal(await links.first().textContent(), 'Inside the runtime');
  assert.ok(urls.every(url => !url.includes('lindera_wasm_bg')));
  blockDictionary = true;
  await query.fill('実践');
  await query.press('Enter');
  await page.getByText(/本文検索を利用できない/).waitFor();
  assert.equal(await links.count(), 1);
  assert.equal(await links.first().textContent(), 'Swift の実践');
  blockDictionary = false;
  await query.fill('メモリの消費を減らす ＨＴＴＰ＿４０８');
  await query.press('Enter');
  await links.first().waitFor();
  assert.equal(await links.count(), 1);
  assert.equal(await links.first().getAttribute('href'), 'https://example.org/runtime');
  assert.ok(urls.some(url => url.startsWith(root + 'assets/lindera_wasm_bg-')));
  assert.ok(urls.every(url => !url.includes(encodeURIComponent('メモリ'))));
  await page.getByLabel('配信元').selectOption('Mobile');
  assert.equal(await links.count(), 0);
  await page.getByRole('button', { name: 'リセット' }).click();
  await query.fill('メモリ HTTP_409');
  await query.press('Enter');
  await page.getByText(/本文・RSS の語句も検索しました/).waitFor();
  assert.equal(await links.count(), 0);
  await query.fill('自動化');
  assert.equal(await links.count(), 1);
  await page.getByRole('button', { name: 'CI/CD', exact: true }).click();
  await query.fill('');
  assert.equal(await links.count(), 1);
  await page.getByLabel('本文ありのみ').check();
  assert.equal(await links.count(), 0);
  await page.getByRole('button', { name: 'リセット' }).click();
  assert.equal(await links.count(), 3);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.getByRole('radio', { name: '意味で探す' }).check();
  await query.fill('SecretQuery');
  assert.ok(urls.every(url => url.startsWith(root) && !url.includes('semantic') && !url.endsWith('.f32')));
  index.articles_sha256 = 'a'.repeat(64);
  await page.getByRole('button', { name: '検索', exact: true }).click();
  await page.getByText(/キーワード検索に戻しました/).waitFor();
  assert.ok(urls.every(url => url.startsWith(root)), 'stale index should fail before model download');
  index.articles_sha256 = await checksum(sqlite);
  await page.getByRole('radio', { name: '意味で探す' }).check();
  await page.getByRole('button', { name: '検索', exact: true }).click();
  await page.getByText(/キーワード検索に戻しました/).waitFor();
  assert.ok(urls.some(url => url.startsWith(remote)));
  assert.ok(urls.every(url => !url.includes('SecretQuery')));
  await query.fill('runtime');
  assert.equal(await links.count(), 1);
  if (cache) {
    real = await passageVectors(index);
    index.vectors_sha256 = await checksum(real);
    // Seed the browser cache from the local pinned model in bounded chunks.
    // Large ONNX files exceed the DevTools protocol's single-response limit.
    for (const file of ['config.json', 'tokenizer.json', 'tokenizer_config.json', 'onnx/model_quantized.onnx']) {
      const path = join(cache, index.model, index.revision, file);
      await page.evaluate(() => { window.parts = []; });
      for await (const piece of createReadStream(path, { highWaterMark: 4 * 1024 * 1024 })) {
        await page.evaluate(data => window.parts.push(Uint8Array.fromBase64(data)), piece.toString('base64'));
      }
      await page.evaluate(async (url) => {
        const store = await caches.open('transformers-cache');
        await store.put(url, new Response(new Blob(window.parts)));
        delete window.parts;
      }, remote + file);
    }
    await query.fill('不要になったオブジェクトを解放してメモリを回収する方法');
    assert.equal(await links.count(), 0);
    await page.getByRole('radio', { name: '意味で探す' }).check();
    await page.getByRole('button', { name: '検索', exact: true }).click();
    await page.getByText(/関連度順|キーワード検索に戻しました/).waitFor({ timeout: 30000 });
    assert.equal(await page.locator('#order').textContent(), '関連度順', JSON.stringify({ urls, errors }));
    assert.equal(await links.count(), 3);
    assert.equal(await links.first().textContent(), 'Inside the runtime');
    assert.ok(urls.every(url => url.startsWith(root) || url.startsWith(remote)));
  }
  // Some publishers provide no explicit categories.
  const untagged = await fixtureDB();
  untagged.run('DELETE FROM article_tags');
  sqlite = Buffer.from(untagged.export());
  untagged.close();
  await page.reload();
  await links.first().waitFor();
  const tags = page.getByRole('combobox', { name: 'タグ' });
  assert.equal(await tags.isDisabled(), true);
  assert.equal(await tags.textContent(), '配信タグなし');
  assert.deepEqual(errors, []);
});
