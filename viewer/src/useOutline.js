import { useEffect, useState } from "react";

import { normaliseOutline } from "./outline.js";

// The PDF's own table of contents, as entries to show (see normaliseOutline),
// or null while it's being read, and for a PDF that has none.
export default function useOutline(pdf) {
  // The result says which document it belongs to, so a new document never
  // shows the last one's contents while its own are read.
  const [result, setResult] = useState({ pdf: null, items: null });

  useEffect(() => {
    if (!pdf || typeof pdf.getOutline !== "function") return undefined;
    let cancelled = false;
    pdf.getOutline().then(
      (raw) => {
        if (!cancelled) setResult({ pdf, items: normaliseOutline(raw) });
      },
      () => {
        // A PDF whose outline can't be read is shown without contents.
        if (!cancelled) setResult({ pdf, items: null });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pdf]);

  return result.pdf === pdf ? result.items : null;
}
