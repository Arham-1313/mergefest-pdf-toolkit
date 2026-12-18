import { useEffect, useState } from "react";

import { diffTokens, extractPageWordTokens } from "./diff.js";
import diffSource from "./diff.js?raw";
import workerSource from "./diffWorker.js?raw";
import { loadDocument } from "./pdfjs.js";

async function extractAllTokens(pdf, isCancelled) {
  const tokens = [];
  for (let i = 1; i <= pdf.numPages; i += 1) {
    if (isCancelled()) return null;
    const page = await pdf.getPage(i);
    if (isCancelled()) return null;
    const viewport = page.getViewport({ scale: 1 });
    const textContent = await page.getTextContent();
    tokens.push(...extractPageWordTokens(textContent, i, viewport.height));
  }
  return tokens;
}

// Bundle diff.js and diffWorker.js into a self-contained Blob Worker at runtime
// so all helper functions are present and webpack 4 / CJS builds need no import.meta.url.
function buildWorkerCode() {
  const cleanDiff = diffSource.replace(/^export\s+/gm, "");
  const cleanWorker = workerSource.replace(/^import\s+[^;]+;\s*/gm, "");
  return `${cleanDiff}\n${cleanWorker}`;
}

function runDiff(oldTokens, newTokens) {
  if (typeof Worker === "undefined" || typeof Blob === "undefined" || !URL.createObjectURL) {
    return Promise.resolve(diffTokens(oldTokens, newTokens));
  }
  return new Promise((resolve) => {
    const code = buildWorkerCode();
    const blob = new Blob([code], { type: "application/javascript" });
    const url = URL.createObjectURL(blob);
    const worker = new Worker(url);
    const cleanup = () => {
      worker.terminate();
      URL.revokeObjectURL(url);
    };
    worker.onmessage = (event) => {
      if (event.data && event.data.id === 1) {
        cleanup();
        resolve(event.data.result);
      }
    };
    worker.onerror = () => {
      cleanup();
      resolve(diffTokens(oldTokens, newTokens));
    };
    worker.postMessage({ id: 1, oldTokens, newTokens });
  });
}

export default function useCompare(oldUrl, newUrl) {
  const [state, setState] = useState({
    key: null,
    loading: true,
    result: null,
    error: null,
  });

  const key = oldUrl && newUrl ? `${oldUrl}::${newUrl}` : null;

  useEffect(() => {
    if (!oldUrl || !newUrl) return undefined;

    let cancelled = false;
    const oldTask = loadDocument(oldUrl);
    const newTask = loadDocument(newUrl);

    Promise.all([oldTask.promise, newTask.promise])
      .then(async ([oldPdf, newPdf]) => {
        if (cancelled || !oldPdf || !newPdf) return;
        const [oldTokens, newTokens] = await Promise.all([
          extractAllTokens(oldPdf, () => cancelled),
          extractAllTokens(newPdf, () => cancelled),
        ]);
        if (cancelled || !oldTokens || !newTokens) return;
        const result = await runDiff(oldTokens, newTokens);
        if (!cancelled) {
          setState({ key, loading: false, result, error: null });
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setState({ key, loading: false, result: null, error });
        }
      });

    return () => {
      cancelled = true;
      oldTask.destroy();
      newTask.destroy();
    };
  }, [oldUrl, newUrl, key]);

  if (!key || state.key !== key) {
    return { loading: Boolean(key), result: null, error: null };
  }
  return state;
}
