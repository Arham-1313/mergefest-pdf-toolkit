import { useCallback, useEffect, useState } from "react";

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

// What the progress bar shows for a download report. PDF.js can report
// progress hundreds of times for one file, so the viewer only re-renders when
// this changes: a whole percent when the size is known, and otherwise the
// megabytes downloaded (to 0.1 MB below 10 MB, whole MB above).
export function shownProgress({ loaded, total }) {
  if (total > 0) {
    return { percent: Math.min(100, Math.floor((loaded / total) * 100)), mb: null };
  }
  const mb = loaded / (1024 * 1024);
  return { percent: null, mb: mb < 10 ? Math.floor(mb * 10) / 10 : Math.floor(mb) };
}

function sameProgress(a, b) {
  return a !== null && a.percent === b.percent && a.mb === b.mb;
}

// Runs the callback on the next frame, and returns a function that cancels it.
function nextFrame(callback) {
  if (typeof requestAnimationFrame === "function") {
    const id = requestAnimationFrame(callback);
    return () => cancelAnimationFrame(id);
  }
  const id = setTimeout(callback, 16);
  return () => clearTimeout(id);
}

// Each attempt at loading a URL gets its own key, so nothing from an earlier
// attempt or an earlier URL is ever handed out for the current one. A
// fillable viewer opens the file with other settings, so that's in the key too.
function keyOf(url, attempt, fillable) {
  return `${attempt} ${fillable ? "fillable" : "view"} ${url}`;
}

export default function useDocument(url, fillable = false) {
  // Bumping this loads the same URL again, for "Try again".
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState({ key: null, ...NOTHING });
  const [progress, setProgress] = useState({ key: null, shown: null });

  useEffect(() => {
    if (!url) return undefined;

    const key = keyOf(url, attempt, fillable);
    let cancelled = false;
    let latest = null;
    let shown = null;
    let cancelFrame = null;

    // A burst of reports causes at most one update a frame, and only when
    // what the bar shows has changed.
    const onProgress = (report) => {
      latest = report;
      if (cancelFrame) return;
      cancelFrame = nextFrame(() => {
        cancelFrame = null;
        if (cancelled) return;
        const next = shownProgress(latest);
        if (sameProgress(shown, next)) return;
        shown = next;
        setProgress({ key, shown: next });
      });
    };

    let task;
    try {
      task = loadDocument(url, fillable ? { onProgress, fillable } : { onProgress });
    } catch (error) {
      if (isMissingWorkerError(error)) {
        console.error(MISSING_WORKER_MESSAGE, error);
      }
      queueMicrotask(() => {
        if (!cancelled) setLoaded({ key, pdf: null, error });
      });
      return () => {
        cancelled = true;
      };
    }
    task.promise.then(
      (pdf) => {
        if (!cancelled) setLoaded({ key, pdf, error: null });
      },
      (error) => {
        if (!cancelled) {
          if (isMissingWorkerError(error)) {
            console.error(MISSING_WORKER_MESSAGE, error);
          }
          setLoaded({ key, pdf: null, error });
        }
      },
    );

    return () => {
      cancelled = true;
      if (cancelFrame) cancelFrame();
      task.destroy();
    };
  }, [url, attempt, fillable]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  // Until the current attempt has finished, don't hand out an earlier
  // document, error or progress.
  const key = keyOf(url, attempt, fillable);
  const current = url && loaded.key === key ? loaded : NOTHING;
  const loading = Boolean(url) && !current.pdf && !current.error;
  return {
    pdf: current.pdf,
    error: current.error,
    progress: loading && progress.key === key ? progress.shown : null,
    retry,
  };
}
