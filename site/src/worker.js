import { env, pipeline } from '@huggingface/transformers';
import loaderURL from '../node_modules/onnxruntime-web/dist/ort-wasm-simd-threaded.mjs?url';
import wasmURL from '../node_modules/onnxruntime-web/dist/ort-wasm-simd-threaded.wasm?url';
import { MODEL, queryText } from './model.js';
import { assertManifest, checksum, rankChunks } from './semantic.js';

env.allowLocalModels = false;
env.backends.onnx.wasm.numThreads = 1;
env.backends.onnx.wasm.wasmPaths = {
  mjs: new URL(loaderURL, self.location.href).href,
  wasm: new URL(wasmURL, self.location.href).href,
};

async function asset(base, name) {
  const response = await fetch(new URL(name, base));
  if (!response.ok) throw new Error('Index unavailable');
  return response;
}

async function initialize({ base, digest }) {
  const index = await (await asset(base, 'semantic.json')).json();
  assertManifest(index);
  if (digest !== index.articles_sha256) throw new Error('Stale catalogue');
  const buffer = await (await asset(base, index.vectors)).arrayBuffer();
  if (buffer.byteLength !== index.ids.length * MODEL.dimensions * 4 ||
      await checksum(buffer) !== index.vectors_sha256) throw new Error('Stale vectors');

  self.postMessage({ status: 'モデルを準備しています…' });
  const extract = await pipeline('feature-extraction', MODEL.model, {
    revision: MODEL.revision, dtype: MODEL.dtype, device: 'wasm',
    progress_callback(event) {
      if (event.status === 'progress' && event.file.endsWith('.onnx') && event.total > 0) {
        self.postMessage({ status: 'モデルを読み込んでいます… ' + Math.round(event.progress) + '%' });
      }
    },
  });
  return { index, vectors: new Float32Array(buffer), extract };
}

let ready;
self.onmessage = async ({ data }) => {
  try {
    ready ??= initialize(data);
    const { index, vectors, extract } = await ready;
    self.postMessage({ status: '記事を比較しています…' });
    const query = await extract(queryText(data.query), { pooling: 'mean', normalize: true });
    self.postMessage({ scores: rankChunks(index, vectors, query.data) });
  } catch {
    self.postMessage({ failed: true });
  }
};
