import wasmURL from 'lindera-wasm-ipadic-web/lindera_wasm_bg.wasm?url';
import { fingerprints, japanese, makeTokenizer } from './lexical.js';

let tokenizer;
self.onmessage = async ({ data: { query, salt } }) => {
  try {
    const normalized = query.normalize('NFKC').trim();
    if (japanese.test(normalized) && !tokenizer) {
      self.postMessage({ status: '日本語辞書を読み込んでいます…' });
      tokenizer = await makeTokenizer(new URL(wasmURL, self.location.href));
    }
    const groups = await Promise.all(normalized.split(/\s+/).map(word =>
      fingerprints(word, salt, tokenizer)));
    self.postMessage({ groups });
  } catch {
    self.postMessage({ failed: true });
  }
};
