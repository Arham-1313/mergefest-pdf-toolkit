import { diffTokens } from "./diff.js";

self.onmessage = (event) => {
  const { id, oldTokens, newTokens } = event.data;
  const result = diffTokens(oldTokens, newTokens);
  self.postMessage({ id, result });
};
