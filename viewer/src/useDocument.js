import { useEffect, useState } from "react";

import { loadDocument } from "./pdfjs.js";

const NOTHING = { pdf: null, error: null };

export const MISSING_WORKER_MESSAGE =
  "PDF.js worker is not configured. Call setWorkerSrc() before rendering (see the README).";

export function isMissingWorkerError(error) {
  return Boolean(
    error &&
    typeof error.message === "string" &&
    error.message.includes("GlobalWorkerOptions.workerSrc"),
  );
}

export default function useDocument(url) {
  const [loaded, setLoaded] = useState({ url: null, ...NOTHING });

  useEffect(() => {
    if (!url) return undefined;

    let cancelled = false;
    let task;
    try {
      task = loadDocument(url);
    } catch (error) {
      if (isMissingWorkerError(error)) {
        console.error(MISSING_WORKER_MESSAGE, error);
      }
      queueMicrotask(() => {
        if (!cancelled) setLoaded({ url, pdf: null, error });
      });
      return () => {
        cancelled = true;
      };
    }
    task.promise.then(
      (pdf) => {
        if (!cancelled) setLoaded({ url, pdf, error: null });
      },
      (error) => {
        if (!cancelled) {
          if (isMissingWorkerError(error)) {
            console.error(MISSING_WORKER_MESSAGE, error);
          }
          setLoaded({ url, pdf: null, error });
        }
      },
    );

    return () => {
      cancelled = true;
      task.destroy();
    };
  }, [url]);

  // Until the new URL has loaded, don't hand out the previous document.
  return loaded.url === url ? loaded : NOTHING;
}
