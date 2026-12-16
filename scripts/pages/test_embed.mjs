// This optional test uses the real pinned model, never live feeds.
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { embed, encoder } from './embed.mjs';
import { MODEL, queryText } from '../../site/src/model.js';

test('real model finds an idea present only in the body', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'rss-encoder-'));
  const model = await encoder();
  try {
    await embed([
      { id: 1, text: 'Weekly notes. This recipe explains making a sourdough loaf with flour and water.' },
      { id: 2, text: 'Weekly notes. A discussion about Swift programming, building iOS applications in Xcode.' },
    ], directory, model);
    const metadata = JSON.parse(await readFile(join(directory, 'semantic.json')));
    assert.deepEqual(metadata.ids, [1, 2]);
    assert.equal(metadata.revision, MODEL.revision);
    const bytes = await readFile(join(directory, metadata.vectors));
    assert.equal(bytes.length, 2 * MODEL.dimensions * 4);
    const query = await model(queryText('iPhone向けのアプリを開発する'), { pooling: 'mean', normalize: true });
    const scores = metadata.ids.map((_, k) => {
      let norm = 0;
      const score = query.data.reduce((sum, value, i) => {
        const x = bytes.readFloatLE((k * MODEL.dimensions + i) * 4);
        norm += x * x;
        return sum + value * x;
      }, 0);
      assert.ok(Math.abs(norm - 1) < 0.0001);
      return score;
    });
    assert.ok(scores[1] > scores[0], JSON.stringify(scores));
  } finally {
    await model.dispose();
    await rm(directory, { recursive: true, force: true });
  }
});
