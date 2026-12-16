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

export function selectArticles(articles, { query = '', tag, source, bodyOnly, scores }) {
  const words = normalize(query).trim().split(/\s+/);
  const selected = articles.filter((article) =>
    (!tag || article.tags.includes(tag)) &&
    (!source || article.source === source) &&
    (!bodyOnly || article.basis === 'body') &&
    (scores ? scores.has(article.id) : words.every((word) => article.keywords.includes(word)))
  );
  if (scores) selected.sort((a, b) => scores.get(b.id) - scores.get(a.id));
  return selected;
}
