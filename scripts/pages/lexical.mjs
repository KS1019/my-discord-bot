// Pipe in allowed text; only opaque, unordered term IDs return to the indexer.
import { readFile } from 'node:fs/promises';
import { fingerprints, makeTokenizer } from '../../site/src/lexical.js';

const wasm = new URL('../../site/node_modules/lindera-wasm-ipadic-web/lindera_wasm_bg.wasm', import.meta.url);
const tokenizer = await makeTokenizer(await readFile(wasm));
let input = '';
process.stdin.setEncoding('utf8');
for await (const chunk of process.stdin) input += chunk;
const { salt, documents } = JSON.parse(input);
const rows = [];
for (const document of documents) rows.push(await fingerprints(document, salt, tokenizer));
process.stdout.write(JSON.stringify(rows));
