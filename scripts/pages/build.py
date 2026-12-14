"""Rebuild only from public feed URLs. Never load the Discord bot or delivery store."""
import calendar
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import feedparser

import fetch

ROOT = Path(__file__).resolve().parents[2]
MAX_PER_FEED = 15
MAX_ARTICLES = 150
MAX_CHARS = 2400


def compact(text):
    return " ".join(text.split())


class VisibleText(HTMLParser):
    """Prefer article, then main, then body paragraphs; ignore scripts and navigation."""
    skip = {"script", "style", "nav", "aside", "footer", "form", "button", "svg", "noscript",
            "iframe", "template", "dialog", "canvas", "head"}
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
            "param", "source", "track", "wbr"}
    blocks = {"p", "pre", "blockquote", "li", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.content = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "meta" and (attrs.get("name") or "").lower() in ("robots", fetch.BOT.lower()):
            fetch.enforce_directives(attrs.get("content") or "")
        if tag in self.void:
            return
        if len(self.stack) >= 128:
            raise ValueError("HTML too deep")
        hidden = ("hidden" in attrs or attrs.get("aria-hidden") == "true"
                  or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden",
                               attrs.get("style") or "", re.I))
        self.stack.append((tag, bool(hidden or tag in self.skip)))

    def handle_endtag(self, tag):
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, text):
        if not text.strip() or any(hidden for _, hidden in self.stack):
            return
        tags = {tag for tag, _ in self.stack}
        level = 3 if "article" in tags else 2 if "main" in tags else int(bool(tags & self.blocks))
        self.content.append((level, text))

    def extract(self, markup, *, page=False):
        self.feed(markup)
        self.close()
        level = max((k for k, _ in self.content), default=0) if page else 0
        if page and not level:
            return ""
        return compact(" ".join(text for k, text in self.content if k >= level))


def article_text(data, headers):
    mime = headers.get("content-type", "").split(";")[0].strip().lower()
    fetch.enforce_directives(headers.get("x-robots-tag", ""))
    if mime not in {"text/html", "application/xhtml+xml"}:
        return ""
    text = VisibleText().extract(data.decode("utf-8-sig", "replace"), page=True)
    return text[:MAX_CHARS] if len(text) >= 60 and "\ufffd" not in text else ""


@dataclass
class Entry:
    url: str
    title: str
    source: str
    published_at: str | None
    tags: list[str]
    indexed_from: str
    text: str  # Used in memory only. Never bind this column into SQLite.


def entries(base, xml):
    # BytesIO is important: feedparser must not interpret input as a path or a second URL.
    parsed = feedparser.parse(io.BytesIO(xml), resolve_relative_uris=False)
    source = compact(parsed.feed.get("title") or urlsplit(base).hostname)[:120]
    for raw in parsed.entries[:MAX_PER_FEED * 3]:
        title = compact(raw.get("title") or "")[:240]
        if not title or not raw.get("link"):
            continue
        try:
            url = fetch.clean_url(urljoin(base, raw.link))
        except ValueError:
            continue
        stamp = raw.get("published_parsed") or raw.get("updated_parsed")
        published = None
        if stamp:
            try:
                published = datetime.fromtimestamp(calendar.timegm(stamp), UTC).isoformat()
            except (ValueError, OverflowError, OSError):
                pass
        tags = [compact(t.get("term") or "") for t in raw.get("tags", [])]
        tags = list(dict.fromkeys(t for t in tags if t and len(t) <= 48 and "://" not in t))[:12]
        contents = [c.get("value", "") for c in raw.get("content", [])]
        markup = next((value for value in contents if value), raw.get("summary") or "")
        try:
            text = VisibleText().extract(markup)[:MAX_CHARS]
        except fetch.Restricted:
            continue
        except ValueError:
            text = ""
        yield Entry(url, title, source, published, tags, "feed" if text else "title", text)


def public_feeds(lines):
    """Only reviewed URLs still present in the bot's feed registration file."""
    reviewed = set(Path(__file__).with_name("public_feeds.txt").read_text().splitlines())
    return list(dict.fromkeys(line.strip() for line in lines if line.strip() in reviewed))


def collect(lines, client):
    result = {}
    for line in lines:
        url = line.strip()
        if not url or url.startswith("#"):
            continue
        try:
            base, headers, xml = client.get(fetch.clean_url(url))
            fetch.enforce_directives(headers.get("x-robots-tag", ""))
            feed = list(entries(base, xml))
        except fetch.DOWNLOAD_ERRORS:
            print("Skipped unavailable or restricted feed")
            continue
        added = 0
        for row in feed:
            if row.url in result:
                continue
            try:
                fetch.public_ip(urlsplit(row.url).hostname)
            except fetch.DOWNLOAD_ERRORS:
                continue
            try:
                _, headers, data = client.get(row.url)
                text = article_text(data, headers)
                if text:
                    row.indexed_from, row.text = "body", text
            except fetch.Restricted:
                continue
            except fetch.DOWNLOAD_ERRORS:
                pass
            result[row.url] = row
            added += 1
            if len(result) >= MAX_ARTICLES:
                return list(result.values())
            if added >= MAX_PER_FEED:
                break
    return list(result.values())


def passages(article_id, row):
    heading = compact(row.title[:110] + " " + " ".join(row.tags)[:60])
    start = 0
    while True:
        yield {"id": article_id, "text": compact(heading + " " + row.text[start:start + 320])}
        if start + 320 >= len(row.text):
            return
        start += 280


def encode(items, path):
    subprocess.run(["node", str(Path(__file__).with_name("embed.mjs")), str(path)],
                   input=json.dumps(items).encode(), cwd=ROOT, check=True, timeout=900)


def export(rows, output, encoder=encode):
    if not rows:
        raise ValueError("No public entries; refusing to publish an empty snapshot")
    if output.exists():
        raise ValueError("Rebuild the site first to generate a fresh index")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp)
        db_path = path / "articles.sqlite"
        items = []
        with closing(sqlite3.connect(db_path)) as db, db:
            db.executescript("""
                CREATE TABLE articles(id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL, source TEXT NOT NULL, published_at TEXT, summary TEXT,
                    indexed_from TEXT NOT NULL CHECK(indexed_from IN ('body','feed','title')));
                CREATE TABLE article_tags(article_id INTEGER, tag TEXT,
                    PRIMARY KEY(article_id,tag)) WITHOUT ROWID;
            """)
            for i, row in enumerate(rows, start=1):
                db.execute("INSERT INTO articles VALUES (?, ?, ?, ?, ?, NULL, ?)",
                           (i, row.url, row.title, row.source, row.published_at, row.indexed_from))
                db.executemany("INSERT INTO article_tags VALUES (?, ?)", [(i, t) for t in row.tags])
                items.extend(passages(i, row))
        encoder(items, path)
        meta_path = path / "semantic.json"
        meta = json.loads(meta_path.read_text())
        vectors_path = path / "vectors.f32"
        if (meta["ids"] != [x["id"] for x in items] or meta["vectors"] != vectors_path.name
                or vectors_path.stat().st_size != len(items) * meta["dimensions"] * 4
                or set(path.iterdir()) != {meta_path, db_path, vectors_path}):
            raise ValueError("Incomplete index or unexpected file")
        meta["articles_sha256"] = hashlib.sha256(db_path.read_bytes()).hexdigest()
        meta["vectors_sha256"] = hashlib.sha256(vectors_path.read_bytes()).hexdigest()
        meta_path.write_text(json.dumps(meta, separators=(",", ":")))
        path.rename(output)


if __name__ == "__main__":
    registered = (ROOT / "rss_links.txt").read_text().splitlines()
    articles = collect(public_feeds(registered), fetch.Fetcher())
    export(articles, ROOT / "site/dist/data")
    print("Indexed", len(articles), "public links;", sum(a.indexed_from == "body" for a in articles),
          "from article bodies.")
