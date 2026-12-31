const normalize = (text) => text.normalize('NFKC').toLowerCase();

export function safeLink(raw) {
  try {
    const url = new URL(raw);
    if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) {
      return url.href;
    }
  } catch {
    // A malformed feed item should not prevent browsing the other sources.
  }
  return null;
}

// Load the small, public catalogue once. No query text reaches SQL or a URL.
export function readCatalog(db) {
  db.run('PRAGMA query_only = ON');
  const [rows] = db.exec(`
    SELECT a.id, a.url, a.title, a.source, a.published_at, a.summary, a.indexed_from, t.tag
    FROM articles AS a LEFT JOIN article_tags AS t ON a.id = t.article_id
    ORDER BY julianday(a.published_at) DESC, a.id DESC, t.tag
  `);
  const byId = new Map();
  for (const [id, raw, title, source, date, summary, basis, tag] of rows?.values ?? []) {
    if (!byId.has(id)) {
      const url = safeLink(raw);
      if (!url) continue;
      byId.set(id, { id, url, title, source, date, summary, basis, tags: [] });
    }
    if (tag) byId.get(id).tags.push(tag);
  }
  return Array.from(byId.values(), (row) => ({
    ...row,
    keywords: normalize([row.title, row.source, row.summary, ...row.tags].join(' ')),
  }));
}

// Metadata-only clients may still have the previous SQLite snapshot cached.
export function readTerms(db, articles) {
  if (!db.exec("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lexical_meta'").length) return null;
  const byId = new Map(articles.map(article => [article.id, article]));
  for (const article of articles) article.terms = new Set();
  const [rows] = db.exec('SELECT article_id, lower(hex(digest)) FROM article_terms');
  for (const [id, hash] of rows?.values ?? []) byId.get(id)?.terms.add(hash);
  return db.exec('SELECT salt FROM lexical_meta')[0].values[0][0];
}

export function selectArticles(articles, { query = '', tag, source, bodyOnly, scores, groups }) {
  const words = normalize(query).trim().split(/\s+/);
  const selected = articles.filter((article) =>
    (!tag || article.tags.includes(tag)) &&
    (!source || article.source === source) &&
    (!bodyOnly || article.basis === 'body') &&
    (scores ? scores.has(article.id) : words.every((word, i) =>
      article.keywords.includes(word) ||
      (groups?.[i]?.length && groups[i].every(hash => article.terms.has(hash)))
    ))
  );
  if (scores) selected.sort((a, b) => scores.get(b.id) - scores.get(a.id));
  return selected;
}
