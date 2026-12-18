import React from "react";

import { ZOOM_STEPS } from "./layout.js";

function sanitizeFileName(name) {
  if (typeof name !== "string") return undefined;
  const cleaned = Array.from(name, (ch) => (ch.charCodeAt(0) < 32 ? "-" : ch))
    .join("")
    .replace(/[<>:"/\\|?*]/g, "-")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return undefined;
  return cleaned.toLowerCase().endsWith(".pdf") ? cleaned : `${cleaned}.pdf`;
}

// Buttons that can't be used right now get aria-disabled instead of disabled.
// A disabled button drops focus, so a keyboard user pressing Next on the last
// page, or Zoom in at 400%, would suddenly be nowhere.
function guard(unavailable, action) {
  return {
    "aria-disabled": unavailable ? "true" : undefined,
    onClick: unavailable ? undefined : action,
  };
}

export default function Toolbar({
  title,
  compact = false,
  page,
  pageCount,
  scale,
  downloadUrl,
  fullscreen,
  canFullscreen,
  fileName,
  onPrevious,
  onNext,
  onZoomIn,
  onZoomOut,
  onFitPage,
  onToggleFullscreen,
}) {
  const ready = pageCount > 0;
  const downloadName = sanitizeFileName(fileName);

  return (
    <div
      className={compact ? "ptk-toolbar ptk-toolbar-compact" : "ptk-toolbar"}
      role="toolbar"
      aria-label="PDF controls"
    >
      <div className="ptk-toolbar-group ptk-page-controls">
        <button
          type="button"
          className="ptk-button"
          {...guard(!ready || page <= 1, onPrevious)}
          aria-label="Previous page"
          title="Previous page"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="m15 18-6-6 6-6" />
          </svg>
        </button>
        <span className="ptk-page-number">
          <span aria-hidden="true">{ready ? `${page} / ${pageCount}` : "–"}</span>
          {ready && <span className="ptk-visually-hidden">{`Page ${page} of ${pageCount}`}</span>}
        </span>
        <button
          type="button"
          className="ptk-button"
          {...guard(!ready || page >= pageCount, onNext)}
          aria-label="Next page"
          title="Next page"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="m9 18 6-6-6-6" />
          </svg>
        </button>
      </div>

      {title ? (
        <span className="ptk-title" title={title} dir="auto">
          {title}
        </span>
      ) : (
        <span className="ptk-spacer" />
      )}

      <div className="ptk-toolbar-group ptk-zoom-controls">
        <button
          type="button"
          className="ptk-button"
          {...guard(!ready || scale <= ZOOM_STEPS[0], onZoomOut)}
          aria-label="Zoom out"
          title="Zoom out"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="M5 12h14" />
          </svg>
        </button>
        <span className="ptk-zoom">{ready ? `${Math.round(scale * 100)}%` : ""}</span>
        <button
          type="button"
          className="ptk-button"
          {...guard(!ready || scale >= ZOOM_STEPS[ZOOM_STEPS.length - 1], onZoomIn)}
          aria-label="Zoom in"
          title="Zoom in"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
        <button
          type="button"
          className="ptk-button"
          onClick={onFitPage}
          disabled={!ready}
          aria-label="Fit page"
          title="Fit page"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="M4 3h16v18H4zM9 8H7v2M15 8h2v2M7 14v2h2M17 14v2h-2" />
          </svg>
        </button>
      </div>

      {canFullscreen && (
        <button
          type="button"
          className="ptk-button"
          onClick={onToggleFullscreen}
          aria-label={fullscreen ? "Exit full screen" : "Full screen"}
          title={fullscreen ? "Exit full screen" : "Full screen"}
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            {fullscreen ? (
              <path d="M8 3v5H3M16 3v5h5M8 21v-5H3M16 21v-5h5" />
            ) : (
              <path d="M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5" />
            )}
          </svg>
        </button>
      )}

      {downloadUrl &&
        (compact ? (
          <a
            className="ptk-button ptk-download"
            href={downloadUrl}
            download={downloadName ?? true}
            aria-label="Download"
            title="Download"
          >
            <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
              <path d="M12 3v12m-5-5 5 5 5-5M5 17v4h14v-4" />
            </svg>
          </a>
        ) : (
          <a className="ptk-button ptk-download" href={downloadUrl} download={downloadName ?? true}>
            <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
              <path d="M12 3v12m-5-5 5 5 5-5M5 17v4h14v-4" />
            </svg>
            Download
          </a>
        ))}
    </div>
  );
}
