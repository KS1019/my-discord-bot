# Public RSS library

This is a snapshot of public **feed items**, not an export of the Discord bot.
There is no runtime API or server database. The bot and its delivery schedule do
not invoke this workflow. Only URLs in **both** `rss_links.txt` and the independently
reviewed `scripts/pages/public_feeds.txt` are eligible. New bot feeds are not
automatically published. Review rights and remove private or signed URLs
before opting a feed into the allowlist.

## Reproduce before publishing

Run from the repository root with the project's pinned Python 3.15.2 and
uv 0.13.7, and Node 22.23.4.

```sh
uv python install
uv sync --locked --no-dev --no-install-project
npm ci --prefix site --ignore-scripts
.venv/bin/python -m unittest discover -s scripts/pages -v
npm --prefix site test
node --test scripts/pages/test_embed.mjs
PAGES_TEST_ENCODER=1 .venv/bin/python -m unittest discover -s scripts/pages -v
```

The first Python suite is offline and skips real inference. It checks RSS and
Atom, category deduplication, redirects, private DNS, robots, body extraction,
fallback, overlapping chunks, and the three-file public output including a scan
for fixture body text. The Node test downloads the pinned multilingual model
(about 145 MiB, cached under `build/hf/`) and checks that a Japanese query
matches an English **body-only** concept over an identical-title distractor.
The final Python run exercises the same Node subprocess and index files that
ship, including SHA-256 checks and little-endian vector norms. These tests do
not read live articles.

To rebuild from the actual URLs and preview locally, run:

```sh
npm --prefix site run build
.venv/bin/python scripts/pages/build.py
npm --prefix site run preview
```

Build the UI first every time: Vite cleans the output and the indexer refuses
to mix snapshots. The fetcher requests public URLs; no Discord credentials or
third-party inference keys are needed. The UI loads the query model from
Hugging Face only when semantic search is requested. Inference runs locally.

### Optional browser smoke test

After building the UI and running the Node encoder test from the repository
root, use Chromium to exercise the built project subpath on a phone-sized
viewport and desktop:

```sh
# Use a local Chromium executable instead of installing one by setting BROWSER_PATH.
(cd site && npx --no-install playwright-core install chromium --only-shell)
HF_CACHE="$PWD/build/hf" npm --prefix site run test:browser
```

The browser test intercepts network requests and serves fixtures; it does not
read live feeds or publish the site. Without `HF_CACHE`, it tests navigation,
tag and source data, unavailable model handling and mismatched snapshots.
With the local cache it also runs a real query in the WASM worker to retrieve
an English passage using Japanese.

## Scope and limits

- Up to 15 distinct entries per feed and 150 total per build, in feed order.
  This is not a historical archive. Unavailable feeds are skipped and an
  empty snapshot fails the build rather than replacing the last deployment.
- Registered HTTP and feed URLs are upgraded to HTTPS. Only port 443 and
  public DNS answers are used, with a pinned address and hostname-verified
  TLS per request. Standard tracking keys and fragments are removed. Only
  numeric article IDs, YouTube video IDs and eight-character public IDs at
  developer.apple.com/news/ are retained; other query
  strings, embedded credentials and suspicious action paths are skipped.
- Robots policies are checked per host, including redirects. Missing policies
  (404/410) are allowed; access denial, policy lookup failure, excessive crawl
  delays, oversized downloads, unsupported encodings and restricted pages do
  not yield article text. Explicit robots denial, HTTP access restrictions
  (401, 403, 451), and noindex/noai hints skip the record entirely, including
  fallback. Never bypass login, paywalls or access controls.
- Visible UTF-8 article text is preferred over main text and paragraph-level
  fallback. This heuristic does not execute JavaScript or compute CSS.
  The searchable basis is recorded as `body`, `feed` (RSS/Atom description or
  content), or `title`. Each includes title and explicit feed tags. The first
  2,400 text characters are split into 320-character windows (40 overlap).
  Long articles are not indexed in their entirety.
- The model is Xenova/multilingual-e5-small, revision
  `761b726dd34fb83930e26aab4e9ac3899aa1fa78`, q8, mean-pooled and L2-normalized.
  The builder and browser share `site/src/model.js` and Transformers.js 3.8.1.
  Prefixes are `passage: ` for indexed chunks and `query: ` for browser input.
- Only `site/dist/` is packaged. In `data/`, `articles.sqlite` contains
  titles, URLs, sources, optional dates, provenance and RSS categories.
  The reserved summary is NULL, not an article excerpt. `vectors.f32`
  contains one 384-dimensional little-endian Float32 vector per window.
  `semantic.json` lists model settings, per-window article IDs, and digests
  to detect mismatched cached files. IDs are local to a snapshot. No source
  HTML, raw bodies, feed XML, Discord messages, delivery DB or credentials
  belong in the artifact. Public vectors are derived information, **not**
  encryption or a privacy boundary.

## Live sample (2026-12-15 JST)

The first restricted smoke run (up to two eligible links per feed) produced
four body-indexed links from the Yamada aggregator and lucumr and **zero
explicit categories**. An empty tag list is valid; no categories are inferred.
Hacker News requested a 30-second crawl delay (over the 10-second budget),
Lobsters robots rules denied the request, and Ars and Tokizuoh RSS responses
sent noindex. The Apple URL rule was narrowed to the observed public news
format after this sample. A separate Apple smoke test indexed two more
article bodies, also with zero categories. Coverage varies with publisher policies.

## Opt-in deployment

Only after reviewing the public feed list and build, enable **Settings → Pages
→ Source: GitHub Actions**. Run **Actions → Public RSS library** on main with
**Deploy** unchecked first to inspect the one-day artifact. Check the output
contains only `index.html`, compiled JS/CSS/Wasm under `assets/`, and the three
files above. To deploy, rerun with **Deploy** checked. Each run reads fresh
feeds, so it is not an exact replay of an earlier build. Protect the
`github-pages` environment with reviewer approval if the exact artifact must
be reviewed before release. Only deployment gets Pages and OIDC write
permissions. Nothing runs on a push or a schedule.
