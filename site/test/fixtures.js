import initSqlJs from 'sql.js';
import { MODEL } from '../src/model.js';

export async function fixtureDB() {
  const { Database } = await initSqlJs();
  const db = new Database();
  db.run(`
    CREATE TABLE articles (
      id INTEGER PRIMARY KEY, url TEXT, title TEXT, source TEXT,
      published_at TEXT, summary TEXT, indexed_from TEXT
    );
    CREATE TABLE article_tags (article_id INTEGER, tag TEXT);
    INSERT INTO articles VALUES
      (10, 'https://example.org/runtime', 'Inside the runtime', 'Engineering', '2026-11-19T01:30:00Z', NULL, 'body'),
      (15, 'https://example.org/mobile', 'Swift の実践', 'Mobile', '2026-11-20T03:00:00Z', 'iOSの配信を自動化 100%', 'feed'),
      (20, 'https://example.org/news', '<script>alert(1)</script>', 'News', NULL, NULL, 'title'),
      (25, 'javascript:alert(1)', 'No link', 'Unknown', NULL, NULL, 'title');
    INSERT INTO article_tags VALUES (10, 'Swift'), (15, 'Swift'), (15, 'CI/CD'), (10, 'VM');
  `);
  return db;
}

// Synthetic unit vectors; the body of #10 talks about memory management,
// which cannot be discovered from any public text column.
export const manifest = { version: 1, ...MODEL, ids: [10, 15, 10, 20], vectors: 'vectors.f32',
  articles_sha256: 'a'.repeat(64), vectors_sha256: 'b'.repeat(64) };
export function vector(x, y) {
  const data = new Float32Array(MODEL.dimensions);
  data[0] = x;
  data[1] = y;
  return data;
}
export const vectors = new Float32Array([
  ...vector(0, 1), ...vector(0.8, 0.6), ...vector(1, 0), ...vector(0, -1),
]);
