// Only bundle ONNX's CPU/WASM backend. Its matching binary is served locally.
export default {
  resolve: { alias: [{ find: /^onnxruntime-web$/, replacement: 'onnxruntime-web/wasm' }] },
  worker: { format: 'es' },
};
