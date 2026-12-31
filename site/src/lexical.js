// The indexer and the browser worker must use the same IPADIC and normalization.
import init, { loadDictionary, Tokenizer } from 'lindera-wasm-ipadic-web';
import { checksum } from './semantic.js';

export async function makeTokenizer(bytesOrURL) {
  await init({ module_or_path: bytesOrURL });
  return new Tokenizer(loadDictionary('embedded://ipadic'), 'normal');
}

// Keep technical identifiers intact: HTTP_408, CI/CD, C++, package names, etc.
// They should not require downloading a Japanese dictionary on mobile.
const identifier = /(\.?[a-z0-9_]+(?:[./:-][a-z0-9_]+)*(?:\+\+|#)?)/;
export const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
const skip = new Set(['助詞', '助動詞', '記号']);
const utf8 = new TextEncoder();

export async function fingerprints(input, salt, tokenizer) {
  const parts = input.normalize('NFKC').toLowerCase().split(identifier);
  const words = new Set();
  for (const [i, part] of parts.entries()) {
    if (i % 2) {
      words.add(part);
    } else if (japanese.test(part)) {
      for (const token of tokenizer.tokenize(part)) {
        try {
          const details = token.details;
          if (skip.has(details[0]) || !/[\p{L}\p{N}]/u.test(token.surface)) continue;
          const lemma = details[6]; // IPADIC base form
          words.add(lemma && lemma !== '*' ? lemma : token.surface);
        } finally {
          token.free();
        }
      }
    } else {
      for (const word of part.match(/[\p{L}\p{N}]+/gu) ?? []) words.add(word);
    }
  }
  // Keep membership only. Public salts do not prevent guessing a term.
  const hashes = await Promise.all([...words].map(async word =>
    (await checksum(utf8.encode(salt + ':' + word))).slice(0, 32)));
  return hashes.sort();
}
