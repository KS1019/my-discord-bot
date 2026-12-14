// Called by build.py. Text is received on stdin, not stored with the public index.
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { MODEL } from '../../site/src/model.js';

const require = createRequire(new URL('../../site/package.json', import.meta.url));
const { pipeline, env } = require('@huggingface/transformers');

export function encoder() {
  env.allowLocalModels = false;
  env.cacheDir = resolve('build/hf');
  return pipeline('feature-extraction', MODEL.model, {
    revision: MODEL.revision,
    dtype: MODEL.dtype,
  });
}

export async function embed(items, output, model) {
  const bytes = Buffer.alloc(items.length * MODEL.dimensions * 4);
  for (const [index, item] of items.entries()) {
    const { data } = await model('passage: ' + item.text, { pooling: 'mean', normalize: true });
    const norm = data.reduce((sum, x) => sum + x * x, 0);
    if (data.length !== MODEL.dimensions || !Number.isFinite(norm) || Math.abs(norm - 1) > 0.0001) {
      throw new Error('Invalid embedding');
    }
    data.forEach((x, i) => bytes.writeFloatLE(x, (index * MODEL.dimensions + i) * 4));
  }
  const metadata = { version: 1, ...MODEL, ids: items.map(x => x.id), vectors: 'vectors.f32' };
  await writeFile(join(output, metadata.vectors), bytes);
  await writeFile(join(output, 'semantic.json'), JSON.stringify(metadata));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  let input = '';
  process.stdin.setEncoding('utf8');
  for await (const chunk of process.stdin) input += chunk;
  const items = JSON.parse(input);
  const model = await encoder();
  try {
    await embed(items, process.argv[2], model);
  } finally {
    await model.dispose();
  }
}
