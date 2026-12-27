import React, { useMemo, useState } from "react";

import PdfViewer from "./PdfViewer.jsx";
import useCompare from "./useCompare.js";
import useDocument from "./useDocument.js";

function toHighlights(changes, side, activeIndex) {
  const boxes = [];
  changes.forEach((change, idx) => {
    const list = side === "old" ? change.oldBoxes : change.newBoxes;
    const active = idx === activeIndex;
    for (const box of list) {
      boxes.push({
        id: `${change.id}-${box.page}-${box.x}-${box.y}`,
        type: change.type,
        page: box.page,
        x: box.x,
        y: box.y,
        width: box.width,
        height: box.height,
        active,
      });
    }
  });
  return boxes;
}

export default function PdfCompare({
  oldUrl,
  newUrl,
  oldTitle = "Old version",
  newTitle = "New version",
  theme = "light",
  className,
  style,
}) {
  const oldDoc = useDocument(oldUrl);
  const newDoc = useDocument(newUrl);
  const compareKey = oldUrl && newUrl ? `${oldUrl}::${newUrl}` : null;
  const { loading, result, error: diffError } = useCompare(oldDoc.pdf, newDoc.pdf, compareKey);
  const error = oldDoc.error || newDoc.error || diffError;
  const [activeIndex, setActiveIndex] = useState(0);
  const [mobileSide, setMobileSide] = useState("new");

  const changes = useMemo(() => (result ? result.changes : []), [result]);
  const safeIndex = changes.length > 0 ? Math.min(activeIndex, changes.length - 1) : 0;
  const activeChange = changes[safeIndex] || null;

  const oldHighlights = useMemo(
    () => toHighlights(changes, "old", safeIndex),
    [changes, safeIndex],
  );
  const newHighlights = useMemo(
    () => toHighlights(changes, "new", safeIndex),
    [changes, safeIndex],
  );

  let statusText = "Comparing…";
  if (error) {
    statusText = `Couldn't compare: ${error.message}`;
  } else if (!loading && result) {
    if (result.status === "scanned") {
      statusText = "One or both PDFs are scans without selectable text.";
    } else if (result.status === "unrelated") {
      statusText = "These documents have very little text in common.";
    } else if (changes.length === 0) {
      statusText = "No text changes found.";
    } else {
      const { added, removed, changed } = result.summary;
      statusText = `Change ${safeIndex + 1} of ${changes.length} (${added} added, ${removed} removed, ${changed} changed)`;
    }
    if (result.truncated && result.status === "ok") {
      statusText += " — line-level comparison (less precise).";
    }
  }

  return (
    <div
      className={className ? `ptk-compare ${className}` : "ptk-compare"}
      data-theme={theme}
      style={style}
    >
      <div className="ptk-compare-bar">
        <div className="ptk-compare-nav">
          <button
            type="button"
            className="ptk-button"
            onClick={() => setActiveIndex(Math.max(0, safeIndex - 1))}
            disabled={changes.length === 0 || safeIndex <= 0}
            aria-label="Previous change"
            title="Previous change"
          >
            ‹
          </button>
          <span className="ptk-compare-status">{statusText}</span>
          <button
            type="button"
            className="ptk-button"
            onClick={() => setActiveIndex(Math.min(changes.length - 1, safeIndex + 1))}
            disabled={changes.length === 0 || safeIndex >= changes.length - 1}
            aria-label="Next change"
            title="Next change"
          >
            ›
          </button>
        </div>

        <div className="ptk-compare-toggle" role="group" aria-label="Version">
          <button
            type="button"
            className={mobileSide === "old" ? "ptk-button ptk-toggle-active" : "ptk-button"}
            onClick={() => setMobileSide("old")}
          >
            Old
          </button>
          <button
            type="button"
            className={mobileSide === "new" ? "ptk-button ptk-toggle-active" : "ptk-button"}
            onClick={() => setMobileSide("new")}
          >
            New
          </button>
        </div>
      </div>

      <div className="ptk-compare-panes" data-mobile-side={mobileSide}>
        <section className="ptk-compare-pane ptk-compare-pane-old" aria-label={oldTitle}>
          <div className="ptk-compare-pane-title">{oldTitle}</div>
          <PdfViewer
            url={oldUrl}
            document={oldDoc}
            regionLabel="Old version pages"
            theme={theme}
            highlights={oldHighlights}
            focusPage={activeChange ? activeChange.oldPage : null}
          />
        </section>
        <section className="ptk-compare-pane ptk-compare-pane-new" aria-label={newTitle}>
          <div className="ptk-compare-pane-title">{newTitle}</div>
          <PdfViewer
            url={newUrl}
            document={newDoc}
            regionLabel="New version pages"
            theme={theme}
            highlights={newHighlights}
            focusPage={activeChange ? activeChange.newPage : null}
          />
        </section>
      </div>
    </div>
  );
}
