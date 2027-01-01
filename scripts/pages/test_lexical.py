import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import build


class LexicalIndex(unittest.TestCase):
    def test_body_and_feed_lemmas_are_searchable_but_not_exported_as_text(self):
        def encoder(items, output):
            (output / "vectors.f32").write_bytes(bytes(len(items) * 4))
            (output / "semantic.json").write_text(json.dumps({
                "ids": [x["id"] for x in items], "dimensions": 1, "vectors": "vectors.f32",
            }))

        rows = [build.Entry(f"https://example.org/{i}", "記事", "配信元", None, ["CI/CD"],
                            basis, text) for i, (basis, text) in enumerate([
                                ("body", "描画の遅延を減らした。 HTTP_408"),
                                ("feed", "猫と走った。"),
                                ("title", ""),
                            ])]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data"
            build.export(rows, path, encoder)
            database = path / "articles.sqlite"
            for term in ("描画", "減らす", "HTTP_408", "走る"):
                self.assertNotIn(term.encode(), database.read_bytes())
            with closing(sqlite3.connect(database)) as db:
                salt, = db.execute("SELECT salt FROM lexical_meta").fetchone()

                def matches(word):
                    digest = hashlib.sha256(f"{salt}:{word}".encode()).digest()[:16]
                    return [r[0] for r in db.execute(
                        "SELECT article_id FROM article_terms WHERE digest=? ORDER BY article_id", (digest,)
                    )]

                self.assertEqual(matches("減らす"), [1])
                self.assertEqual(matches("走る"), [2])
                self.assertEqual(matches("http_408"), [1])
                self.assertEqual(matches("ci/cd"), [1, 2, 3])
