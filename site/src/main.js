import initSqlJs from 'sql.js';
import wasmURL from 'sql.js/dist/sql-wasm-browser.wasm?url';
import { readCatalog, readTerms, selectArticles } from './catalog.js';
import { checksum } from './semantic.js';

const $ = (id) => document.getElementById(id);
const form = $('search');
const query = $('query');
const mode = form.elements.mode;
const results = $('results');
const base = new URL('./data/', document.baseURI);
const pageSize = 30;
const basisLabel = { body: '本文', feed: 'RSS', title: 'タイトル' };
const dateFormat = new Intl.DateTimeFormat('ja-JP', { year: 'numeric', month: '2-digit', day: '2-digit' });

let articles, snapshot, selection, scores, worker;
let salt, groups, keywordWorker;
let shown = 0;
let pending = false;

function element(name, text, className = '') {
  const node = document.createElement(name);
  node.textContent = text;
  node.className = className;
  return node;
}

function renderArticle(item) {
  const article = document.createElement('article');
  const meta = element('div', '', 'meta');
  meta.append(element('span', item.source, 'publisher'));
  if (item.date && Number.isFinite(Date.parse(item.date))) {
    meta.append(element('time', dateFormat.format(new Date(item.date))));
  }
  meta.append(element('span', basisLabel[item.basis], 'basis ' + (item.basis === 'body' ? 'body' : '')));
  const title = document.createElement('h2');
  const link = element('a', item.title);
  link.href = item.url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  title.append(link);
  article.append(meta, title);
  if (item.summary) article.append(element('p', item.summary));
  if (item.tags.length) {
    const tags = element('div', '', 'tags');
    for (const tag of item.tags) {
      const button = element('button', tag);
      button.setAttribute('aria-pressed', String($('tag').value === tag));
      button.onclick = () => {
        $('tag').value = $('tag').value === tag ? '' : tag;
        render();
        $('tag').focus();
      };
      tags.append(button);
    }
    article.append(tags);
  }
  return article;
}

function appendPage() {
  const next = selection.slice(shown, shown + pageSize);
  results.append(...next.map(renderArticle));
  shown += next.length;
  $('more').hidden = shown >= selection.length;
}

function render() {
  selection = selectArticles(articles, {
    query: mode.value === 'keyword' ? query.value : '',
    source: $('source').value,
    tag: $('tag').value,
    bodyOnly: $('body').checked,
    scores, groups,
  });
  $('count').textContent = selection.length.toLocaleString('ja-JP') + ' 件';
  $('order').textContent = scores ? '関連度順' : '新着順';
  results.replaceChildren();
  if (!selection.length) {
    const preview = salt && mode.value === 'keyword' && query.value.trim() && !groups;
    const message = preview ? 'タイトル・タグ・配信元に一致なし。「検索」で本文・RSS も探せます。'
      : '該当する記事がありません。検索語や絞り込みを変えてみてください。';
    results.append(element('p', articles.length ? message : '記事はまだありません。', 'empty'));
  }
  shown = 0;
  appendPage();
}

function setPending(value, message) {
  pending = value;
  query.readOnly = value;
  $('go').disabled = value;
  $('status').textContent = message;
}

function stopWorker() {
  worker?.terminate();
  worker = undefined;
  keywordWorker?.terminate();
  keywordWorker = undefined;
}

function changeMode() {
  if (pending) stopWorker();
  scores = groups = undefined;
  const semantic = mode.value === 'semantic';
  $('hint').hidden = !semantic;
  $('lexical-hint').hidden = semantic || !salt;
  query.placeholder = semantic ? '例：メモリ消費を減らす方法' : salt ? '例：メモリを減らす' : 'タイトル・タグ・配信元';
  setPending(false, '');
  render();
}

function fallback() {
  stopWorker();
  const semantic = mode.value === 'semantic';
  mode.value = 'keyword';
  changeMode();
  $('status').textContent = semantic ? '意味検索を利用できないため、キーワード検索に戻しました。'
    : '本文検索を利用できないため、タイトル・タグ・配信元のみで検索しました。';
}

form.onsubmit = (event) => {
  event.preventDefault();
  if (pending) return;
  const semantic = mode.value === 'semantic';
  if (!query.value.trim() || (!semantic && !salt)) {
    render();
    return;
  }
  try {
    setPending(true, '検索データを確認しています…');
    const active = semantic
      ? (worker ??= new Worker(new URL('./worker.js', import.meta.url), { type: 'module' }))
      : (keywordWorker ??= new Worker(new URL('./keyword-worker.js', import.meta.url), { type: 'module' }));
    active.onerror = fallback;
    active.onmessage = ({ data }) => {
      if (data.failed) return fallback();
      if (data.status) return setPending(true, data.status);
      scores = data.scores;
      groups = data.groups;
      setPending(false, groups ? '本文・RSS の語句も検索しました。' : '');
      render();
    };
    active.postMessage({ base: base.href, digest: snapshot, query: query.value, salt });
  } catch {
    fallback();
  }
};

form.onchange = (event) => {
  if (event.target.name === 'mode') changeMode();
  else if (event.target !== query) render();
};
$('clear').onclick = () => {
  form.reset();
  changeMode();
};
query.oninput = () => {
  scores = groups = undefined;
  $('status').textContent = '';
  render();
};
$('more').onclick = appendPage;

function addOptions(select, values) {
  for (const text of Array.from(new Set(values)).sort((a, b) => a.localeCompare(b, 'ja'))) {
    select.add(new Option(text, text));
  }
}

async function load() {
  const [SQL, response] = await Promise.all([
    initSqlJs({ locateFile: () => wasmURL }),
    fetch(new URL('articles.sqlite', base)),
  ]);
  if (!response.ok) throw new Error('Catalogue unavailable');
  const bytes = new Uint8Array(await response.arrayBuffer());
  snapshot = await checksum(bytes).catch(() => null);
  const db = new SQL.Database(bytes);
  try {
    articles = readCatalog(db);
    salt = readTerms(db, articles);
  } finally {
    db.close();
  }
  addOptions($('source'), articles.map((item) => item.source));
  addOptions($('tag'), articles.flatMap((item) => item.tags));
  if ($('tag').options.length === 1) {
    $('tag').disabled = true;
    $('tag').options[0].text = '配信タグなし';
  }
  form.querySelector('fieldset').disabled = false;
  document.querySelector('.stats').hidden = false;
  changeMode();
}

load().catch(() => {
  $('status').textContent = '記事一覧を読み込めませんでした。時間をおいて再読み込みしてください。';
});
