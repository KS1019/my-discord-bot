"""Crawl a simulated public feed through the real policy and indexing path."""
import contextlib
import io
import unittest
from unittest.mock import patch

import build
import fetch

ORIGIN = "https://news.example.org"
FEED = ORIGIN + "/rss"
BLOG = "https://blog.example.org"
ROBOTS = "/robots.txt"
ALLOW = (200, {}, b"User-agent: *\nAllow: /")
ARTICLE = (200, {"content-type": "text/html"}, b"<article>" + b"searchable " * 10 + b"</article>")


def feed(*links):
    items = "".join(
        f"<item><title>Post {i}</title><link>{url}</link><category>iOS</category>"
        "<description>private fixture passage</description></item>"
        for i, url in enumerate(links)
    )
    return 200, {}, f'<rss version="2.0"><channel>{items}</channel></rss>'.encode()


class CrawlTests(unittest.TestCase):
    def crawl(self, pages):
        self.requests = []
        self.waits = []

        def read(url, address, limit):
            self.requests.append(url)
            self.assertIn(url, pages, "unexpected request")
            response = pages[url]
            if isinstance(response, Exception):
                raise response
            return response

        with patch("fetch.public_ip", return_value="93.184.216.34"), \
                patch("fetch.request", read), patch("fetch.time.monotonic", return_value=0), \
                patch("fetch.time.sleep", self.waits.append), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            rows = build.collect([FEED], fetch.Fetcher())
        self.log = log.getvalue()
        return rows

    def test_long_delay_is_observed_not_truncated_and_total_wait_is_bounded(self):
        # Like HN, the public feed can be fetched if we actually wait 30s.
        rows = self.crawl({
            ORIGIN + ROBOTS: (200, {}, b"User-agent: *\nCrawl-delay: 30"),
            FEED: feed(ORIGIN + "/first", ORIGIN + "/second"),
            ORIGIN + "/first": ARTICLE,
        })
        self.assertEqual(self.waits, [30, 30])
        self.assertEqual([r.indexed_from for r in rows], ["body", "title"])
        self.assertEqual(rows[1].text, "")

    def test_excessive_delay_skips_feed_and_logs_reason(self):
        rows = self.crawl({ORIGIN + ROBOTS: (200, {}, b"User-agent: *\nRequest-rate: 1/60")})
        self.assertEqual(rows, [])
        self.assertIn("news.example.org", self.log)
        self.assertIn("budget", self.log)
        self.assertEqual(self.waits, [])

    def test_disallowed_path_uses_only_independent_feed_metadata(self):
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW,
            FEED: feed(BLOG + "/blocked", BLOG + "/public"),
            BLOG + ROBOTS: (200, {}, b"User-agent: *\nDisallow: /blocked"),
            BLOG + "/public": ARTICLE,
        })
        self.assertEqual([r.indexed_from for r in rows], ["title", "body"])
        self.assertEqual((rows[0].title, rows[0].tags, rows[0].text), ("Post 0", ["iOS"], ""))
        self.assertNotIn("private fixture", next(build.passages(1, rows[0]))["text"])
        self.assertNotIn(BLOG, self.log)
        self.assertNotIn("Post 0", self.log)

    def test_feed_disallowed_or_noindex_means_no_entries(self):
        self.assertEqual(self.crawl({ORIGIN + ROBOTS: (200, {}, b"User-agent: *\nDisallow: /rss")}), [])
        self.assertEqual(self.crawl({
            ORIGIN + ROBOTS: ALLOW, FEED: (200, {"x-robots-tag": "noindex"}, feed(BLOG)[2]),
        }), [])
        self.assertIn("indexing restricted", self.log)

    def test_rate_limit_stops_host_including_later_items(self):
        for status in (429, 503):
            with self.subTest(status=status):
                rows = self.crawl({
                    ORIGIN + ROBOTS: ALLOW,
                    FEED: feed(BLOG + "/busy", BLOG + "/next", ORIGIN + "/ok"),
                    BLOG + ROBOTS: ALLOW,
                    BLOG + "/busy": (status, {"retry-after": "900"}, b""),
                    ORIGIN + "/ok": ARTICLE,
                })
                self.assertEqual([r.indexed_from for r in rows], ["title", "title", "body"])
                self.assertEqual([r.text for r in rows[:2]], ["", ""])

    def test_explicit_denial_stops_host_and_noindex_wins_over_temporary_failure(self):
        for status in (401, 403, 451, 429, 503):
            with self.subTest(status=status):
                rows = self.crawl({
                    ORIGIN + ROBOTS: ALLOW, FEED: feed(BLOG + "/first", BLOG + "/second"),
                    BLOG + ROBOTS: ALLOW,
                    BLOG + "/first": (status, {"x-robots-tag": "noindex"}, b""),
                })
                self.assertEqual([r.title for r in rows], ["Post 1"] if status in (429, 503) else [])

    def test_inaccessible_robots_and_unsafe_redirects_fail_closed(self):
        for target in ("https://[invalid", "https://127.0.0.1/path", "https://denied.example.net/no"):
            with self.subTest(target=target):
                rows = self.crawl({
                    ORIGIN + ROBOTS: ALLOW,
                    FEED: feed(BLOG + "/start", "https://offline.example.com/no"),
                    BLOG + ROBOTS: ALLOW,
                    BLOG + "/start": (301, {"location": target}, b""),
                    "https://denied.example.net" + ROBOTS: (200, {}, b"User-agent: *\nDisallow: /"),
                    "https://offline.example.com" + ROBOTS: TimeoutError(),
                })
                self.assertEqual(rows, [])

    def test_broken_redirect_is_not_an_independent_article_source(self):
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW, FEED: feed(BLOG + "/redirect"),
            BLOG + ROBOTS: ALLOW, BLOG + "/redirect": (302, {"location": "/gone"}, b""),
            BLOG + "/gone": (410, {}, b""),
        })
        self.assertEqual(rows, [])

    def test_no_retry_of_restricted_url_or_redirect_cycle(self):
        posts = [BLOG + "/hidden", BLOG + "/hidden#again", BLOG + "/alias", BLOG + "/cycle"]
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW, FEED: feed(*posts), BLOG + ROBOTS: ALLOW,
            posts[0]: (200, {"x-robots-tag": "noindex"}, b""),
            posts[2]: (302, {"location": posts[0]}, b""),
            posts[3]: (302, {"location": posts[3]}, b""),
        })
        self.assertEqual(rows, [])
        self.assertEqual(self.requests, [ORIGIN + ROBOTS, FEED, BLOG + ROBOTS, posts[0], *posts[2:]])

    def test_budget_caps_attempts_even_when_articles_opt_out(self):
        links = [BLOG + f"/post{i}" for i in range(build.MAX_PER_FEED + 1)]
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW, FEED: feed(*links), BLOG + ROBOTS: ALLOW,
            **{url: (200, {"x-robots-tag": "noindex"}, b"") for url in links},
        })
        self.assertEqual(rows, [])
        self.assertNotIn(links[-1], self.requests)

    def test_decimal_crawl_delay_rounds_up(self):
        self.crawl({
            ORIGIN + ROBOTS: (200, {}, b"User-agent: *\nCrawl-delay: 4.25  # seconds"),
            FEED: feed(),
        })
        self.assertEqual(self.waits, [5])

    def test_host_budget_counts_redirects(self):
        # The feed and the redirect consume two of this origin's 16 requests.
        links = [ORIGIN + f"/post{i}" for i in range(build.MAX_PER_FEED)]
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW,
            FEED: feed(*links),
            **{url: ARTICLE for url in links},
            links[0]: (302, {"location": "/moved"}, b""),
            ORIGIN + "/moved": ARTICLE,
        })
        self.assertNotIn(links[-1], self.requests)
        self.assertEqual(rows[-1].indexed_from, "title")
        self.assertEqual(len(self.requests), 1 + fetch.MAX_HOST_REQUESTS)

    def test_ambiguous_path_cannot_evade_robots(self):
        for path in ("/a/../private", "/a/%2e%2e/private", "/a/%252e%252e/private",
                     "/a/./private", "//private", "/a%2F..%2Fprivate"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                fetch.clean_url(BLOG + path)

    def test_retry_after_on_robots_stops_before_feed(self):
        for status in (200, 404, 410):
            with self.subTest(status=status):
                rows = self.crawl({
                    ORIGIN + ROBOTS: (status, {"retry-after": "3600"}, ALLOW[2]),
                    FEED: feed(),
                })
                self.assertEqual(rows, [])
                self.assertEqual(self.requests, [ORIGIN + ROBOTS])

    def test_unavailable_article_does_not_index_a_copy(self):
        rows = self.crawl({
            ORIGIN + ROBOTS: ALLOW,
            FEED: feed(BLOG + "/gone", BLOG + "/missing", BLOG + "/error", BLOG + "/ok"),
            BLOG + ROBOTS: ALLOW,
            BLOG + "/gone": (410, {}, b""),
            BLOG + "/missing": (404, {}, b""),
            BLOG + "/error": (500, {}, b""),
            BLOG + "/ok": ARTICLE,
        })
        self.assertEqual([(r.title, r.indexed_from) for r in rows],
                         [("Post 2", "title"), ("Post 3", "body")])
        self.assertEqual(rows[0].text, "")
