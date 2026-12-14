import assert from 'node:assert/strict';
import test from 'node:test';
import { MODEL, queryText } from '../src/model.js';

test('queries match the versioned multilingual E5 index, including Japanese', () => {
  assert.equal(MODEL.model, 'Xenova/multilingual-e5-small');
  assert.match(MODEL.revision, /^[a-f0-9]{40}$/);
  assert.equal(MODEL.dtype, 'q8');
  assert.equal(MODEL.dimensions, 384);
  assert.equal(queryText('  画像の読み込み  '), 'query: 画像の読み込み');
});

import { manifest, vector, vectors } from './fixtures.js';
import { assertManifest, rankChunks } from '../src/semantic.js';

test('body-only concepts can be ranked by the strongest passage without duplicate results', () => {
  const scores = rankChunks(manifest, vectors, vector(1, 0));
  assert.equal(scores.size, 3);
  assert.equal(scores.get(10), 1);
  assert.ok(scores.get(10) > scores.get(15));
  assert.ok(scores.get(15) > scores.get(20));
});

test('reject untrusted or incompatible model metadata before downloading', () => {
  assert.doesNotThrow(() => assertManifest(manifest));
  for (const change of [
    { version: 2 }, { ids: [] }, { ids: ['1'] }, { vectors: 'https://example.org/evil' },
    { model: 'custom' }, { revision: 'main' }, { dimensions: 128 }, { dtype: 'fp32' },
  ]) assert.throws(() => assertManifest({ ...manifest, ...change }));
});

test('corrupted data and non-finite vectors are not silently scored', () => {
  assert.throws(() => rankChunks(manifest, vectors.subarray(1), vector(1, 0)));
  assert.throws(() => rankChunks(manifest, vectors, new Float32Array(3)));
  assert.throws(() => rankChunks(manifest, vectors, vector(NaN, 0)));
});

import { checksum } from '../src/semantic.js';
test('hashes the exact snapshot bytes with SHA-256 to identify mixed Pages caches', async () => {
  assert.equal(await checksum(new TextEncoder().encode('abc')), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  assert.throws(() => assertManifest({ ...manifest, articles_sha256: undefined }));
  assert.throws(() => assertManifest({ ...manifest, vectors_sha256: 'bad' }));
});
