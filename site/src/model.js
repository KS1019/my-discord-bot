// Shared with the indexer. A new model revision requires fresh vectors.
export const MODEL = Object.freeze({
  model: 'Xenova/multilingual-e5-small',
  revision: '761b726dd34fb83930e26aab4e9ac3899aa1fa78',
  dtype: 'q8',
  dimensions: 384,
});

export const queryText = (text) => 'query: ' + text.trim();
