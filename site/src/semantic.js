import { MODEL } from './model.js';

export async function checksum(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), (n) => n.toString(16).padStart(2, '0')).join('');
}

export function assertManifest(index) {
  if (index.version !== 1 || index.vectors !== 'vectors.f32' ||
      !/^[a-f0-9]{64}$/.test(index.articles_sha256) || !/^[a-f0-9]{64}$/.test(index.vectors_sha256) ||
      !Object.entries(MODEL).every(([key, value]) => index[key] === value) ||
      !Array.isArray(index.ids) || !index.ids.length ||
      !index.ids.every((id) => Number.isSafeInteger(id) && id > 0)) {
    throw new Error('Missing or incompatible semantic index');
  }
}

// Each side is L2-normalized, so their dot product is cosine similarity.
// A hit on one passage is enough even when the rest of an article is unrelated.
export function rankChunks(index, vectors, query) {
  assertManifest(index);
  const { ids, dimensions } = index;
  if (vectors.length !== ids.length * dimensions || query.length !== dimensions) {
    throw new Error('Invalid vector length');
  }
  const scores = new Map();
  let offset = 0;
  for (const id of ids) {
    let score = 0;
    for (let i = 0; i < dimensions; i++) score += vectors[offset++] * query[i];
    if (!Number.isFinite(score)) throw new Error('Invalid vector value');
    scores.set(id, Math.max(score, scores.get(id) ?? -Infinity));
  }
  return scores;
}
