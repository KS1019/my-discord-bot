"""Offline tests; no bot imports, authenticated services, or external fetches."""
import hashlib
import json
import os
import socket
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import build
import fetch


RSS = b"""<rss version="2.0"><channel><title>Example</title>
<item><title>Morning notes</title>
<link>https://blog.example.com/actual?utm_campaign=secret#fragment</link>
<category>iOS</category><category>iOS</category><category>Swift</category>
<description>Feed text must not be republished.</description>
<pubDate>Tue, 24 Feb 2026 12:00:00 GMT</pubDate></item>
<item><title>Repeated</title><link>https://blog.example.com/actual</link></item>
<item><title>Other</title><link>https://blog.example.com/other</link>
<description>An RSS-only concept.</description></item>
<item><title>Offline</title><link>https://blog.example.com/offline</link></item>
<item><title>Local</title><link>http://127.0.0.1/admin</link></item>
<item><title>Private</title><link>https://blog.example.com/secret?token=abcdef</link></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Research</title>
<entry><title>New post</title><link rel="alternate" href="/paper"/>
<category term="Research"/><content type="html">&lt;p&gt;Journal&lt;/p&gt;</content>
<updated>2026-03-15T02:00:00Z</updated></entry></feed>"""
ARTICLE = b"""<html><head><title>noise</title></head><body>
<nav>noise</nav><main><div>noise</div><article><h2>Distributed systems</h2>
<p>Body-only concept: fault-tolerant consensus without a central coordinator.</p>
<pre>let result = round()</pre><aside>noise</aside><footer>noise</footer>
<p hidden>noise</p><p aria-hidden="true">noise</p><script>noise</script>
<style>noise</style></article></main></body></html>"""


def response(status=200, data=ARTICLE, **headers):
    return status, {"content-type": "text/html; charset=utf-8", **headers}, data


class PublicNetwork(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(fetch.clean_url("feed://developer.apple.com/news/rss/news.rss"),
                         "https://developer.apple.com/news/rss/news.rss")
        self.assertEqual(fetch.clean_url("http://news.ycombinator.com/item?id=123&utm_source=X#x"),
                         "https://news.ycombinator.com/item?id=123")
        for value in ["javascript:alert(1)", "file:///a", "https://a:b@evil.com/",
                      "https://[::1]/", "https://127.0.0.1/", "https://localhost/",
                      "https://example.com:8443/x", "https://example.com/%0afoo",
                      "https://example.com/abc?secret=private", "https://example.com/?id=private",
                      "https://discord.com/api/webhooks/9999/key", "https://user.local/"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                fetch.clean_url(value)

    def test_apple_news_public_id_is_narrowly_scoped(self):
        url = "https://developer.apple.com/news/?id=a1bc2def"
        self.assertEqual(fetch.clean_url(url + "&utm_medium=test"), url)
        for forbidden in ("https://example.com/news/?id=a1bc2def",
                          "https://developer.apple.com/private/?id=a1bc2def",
                          "https://developer.apple.com/news/?id=1234abcdsecret"):
            with self.assertRaises(ValueError):
                fetch.clean_url(forbidden)

    def test_http_opt_out_precedes_body_handling(self):
        with patch("fetch.HTTPSConnection") as connection, patch("socket.create_connection"), \
                patch("ssl.create_default_context"):
            result = connection.return_value.getresponse.return_value.__enter__.return_value
            result.headers.get_all.return_value = ["noindex"]
            result.getheaders.return_value = [("Content-Encoding", "gzip")]
            result.status = 200
            with self.assertRaises(fetch.Restricted):
                fetch.request("https://blog.example.com/article", "93.184.216.34", 10)
            result.read.assert_not_called()

    def test_mixed_or_local_dns_refused(self):
        with patch("socket.getaddrinfo", return_value=[
            (socket.AF_INET, 1, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, 1, 6, "", ("169.254.169.254", 443)),
        ]), self.assertRaises(ValueError):
            fetch.public_ip("blog.example.com")

    def test_robots_and_redirects(self):
        client = fetch.Fetcher()
        robots = response(200, b"User-agent: *\nDisallow: /private")
        with patch("fetch.public_ip", return_value="93.184.216.34"), patch(
            "fetch.request", side_effect=[robots, response(302, b"", location="http://127.0.0.1/")]
        ) as get, patch("fetch.time.sleep"):
            with self.assertRaises(ValueError):
                client.get("https://blog.example.com/private")
            self.assertEqual(get.call_count, 1)
            with self.assertRaises(ValueError):
                client.get("https://blog.example.com/public")
            self.assertEqual(get.call_count, 2)
            self.assertEqual(get.call_args.args[1], "93.184.216.34")

    def test_redirect_checks_new_robots(self):
        client = fetch.Fetcher()
        with patch("fetch.public_ip", return_value="93.184.216.34"), patch(
            "fetch.request", side_effect=[response(404, b""), response(
                301, b"", location="https://elsewhere.example.com/page"), response(403, b"")]
        ) as get, patch("fetch.time.sleep"), self.assertRaises(ValueError):
            client.get("https://blog.example.com/public")
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args.args[0], "https://elsewhere.example.com/robots.txt")

    def test_directives(self):
        html = {"content-type": "text/html; charset=utf-8"}
        for data, headers in [(ARTICLE, {**html, "x-robots-tag": "noindex"}),
                              (b'<meta name="robots" content="noai">' + ARTICLE, html)]:
            with self.assertRaises(fetch.Restricted):
                build.article_text(data, headers)
        self.assertEqual(build.article_text(ARTICLE, {"content-type": "application/pdf"}), "")

    def test_explicit_robots_denial_is_not_a_network_error(self):
        client = fetch.Fetcher()
        with patch("fetch.public_ip", return_value="93.184.216.34"), patch(
            "fetch.request", return_value=response(200, b"User-agent: *\nDisallow: /")
        ), self.assertRaises(fetch.Restricted):
            client.get("https://blog.example.com/private")


class IndexTests(unittest.TestCase):
    def fixtures(self):
        class Website:
            def get(self, url):
                if url == "https://feed.example.com/rss":
                    return url, {}, RSS
                if url == "https://blog.example.com/actual":
                    return url, {"content-type": "text/html"}, ARTICLE
                raise ValueError("offline")

        with patch("fetch.public_ip", return_value="93.184.216.34"):
            return build.collect(["# ignore", "", "https://feed.example.com/rss"], Website())

    def test_only_reviewed_registered_feeds(self):
        approved = (Path(__file__).with_name("public_feeds.txt")).read_text().splitlines()
        self.assertEqual(len(approved), 7)
        configured = ["# comment", approved[0], "https://unreviewed.example.com/private", approved[0]]
        self.assertEqual(build.public_feeds(configured), [approved[0]])
        self.assertEqual(build.public_feeds([]), [])

    @patch("fetch.public_ip", return_value="93.184.216.34")
    def test_no_fallback_after_explicit_restriction(self, _resolve):
        url = "https://feed.example.com/rss"
        client = Mock()
        client.get.return_value = (url, {"x-robots-tag": "noai"}, RSS)
        self.assertEqual(build.collect([url], client), [])
        client.get.assert_called_once_with(url)
        for restriction in [
            ("", {"content-type": "text/html", "x-robots-tag": "noindex"}, ARTICLE),
            ("", {"content-type": "text/html"}, b'<meta name="robots" content="noai">' + ARTICLE),
            fetch.Restricted("robots"),
        ]:
            client.get.side_effect = [(url, {}, RSS)] + [restriction] * 4
            self.assertEqual(build.collect([url], client), [])

    def test_content_and_provenance(self):
        rows = self.fixtures()
        self.assertEqual([item.indexed_from for item in rows], ["body", "feed", "title"])
        self.assertEqual(rows[0].tags, ["iOS", "Swift"])
        self.assertEqual(rows[0].published_at, "2026-02-24T12:00:00+00:00")
        self.assertIn("fault-tolerant consensus", rows[0].text)
        self.assertIn("Distributed systems", rows[0].text)
        self.assertNotIn("noise", rows[0].text)
        self.assertIn("RSS-only", rows[1].text)
        self.assertEqual(rows[0].url, "https://blog.example.com/actual")

    def test_atom(self):
        row = next(build.entries("https://blog.example.com/feed.xml", ATOM))
        self.assertEqual(row.url, "https://blog.example.com/paper")
        self.assertEqual(row.tags, ["Research"])
        self.assertIn("Journal", row.text)

    def test_export(self):
        rows = self.fixtures()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data"
            def encoder(items, output):
                self.assertIn("Body-only concept", items[0]["text"])
                (output / "vectors.f32").write_bytes(struct.pack("<ff", 1.0, 0.0) * len(items))
                (output / "semantic.json").write_text(json.dumps({
                    "version": 1, "ids": [x["id"] for x in items], "dimensions": 2,
                    "vectors": "vectors.f32",
                }))
            build.export(rows, path, encoder)
            self.assertEqual({f.name for f in path.iterdir()},
                             {"articles.sqlite", "vectors.f32", "semantic.json"})
            with closing(sqlite3.connect(path / "articles.sqlite")) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM articles").fetchone(), (3,))
                self.assertEqual(db.execute("SELECT * FROM article_tags ORDER BY tag").fetchall(),
                                 [(1, "Swift"), (1, "iOS")])
            for f in path.iterdir():
                for sensitive in (b"Body-only", b"Feed text", b"RSS-only", b"secret", b"noise"):
                    self.assertNotIn(sensitive, f.read_bytes())

    def test_overlapping_windows_retain_article_ids(self):
        row = self.fixtures()[0]
        row.text = ("あ" * 300) + "重なり" + ("い" * 340)
        segments = list(build.passages(7, row))
        self.assertEqual([s["id"] for s in segments], [7, 7, 7])
        self.assertTrue(all("重なり" in s["text"] for s in segments[:2]))
        self.assertIn("い", segments[2]["text"])

    @unittest.skipUnless(os.getenv("PAGES_TEST_ENCODER") == "1", "requires pinned model")
    def test_full_fixture(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "data"
            build.export(self.fixtures(), output)
            index = json.loads((output / "semantic.json").read_bytes())
            db = (output / "articles.sqlite").read_bytes()
            raw = (output / "vectors.f32").read_bytes()
            self.assertEqual(index["articles_sha256"], hashlib.sha256(db).hexdigest())
            self.assertEqual(index["vectors_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(index["ids"], [1, 2, 3])
            self.assertEqual(index["dimensions"], 384)
            self.assertEqual(len(raw), 3 * 384 * 4)
            for vector in struct.iter_unpack("<384f", raw):
                self.assertAlmostEqual(sum(x*x for x in vector), 1, places=5)

    def test_empty_or_incomplete_export_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "data"
            for rows in ([], self.fixtures()):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    build.export(rows, output, lambda items, output: None)
                self.assertFalse(output.exists())
