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

function DownloadIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M8 1.5v8.5M4.5 6.5 8 10l3.5-3.5M2.5 11.5v2h11v-2"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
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
      <button
        type="button"
        className="ptk-button"
        {...guard(!ready || page <= 1, onPrevious)}
        aria-label="Previous page"
        title="Previous page"
      >
        ‹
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
        ›
      </button>

      {title ? (
        <span className="ptk-title" title={title} dir="auto">
          {title}
        </span>
      ) : (
        <span className="ptk-spacer" />
      )}

      <button
        type="button"
        className="ptk-button"
        {...guard(!ready || scale <= ZOOM_STEPS[0], onZoomOut)}
        aria-label="Zoom out"
        title="Zoom out"
      >
        −
      </button>
      <span className="ptk-zoom">{ready ? `${Math.round(scale * 100)}%` : ""}</span>
      <button
        type="button"
        className="ptk-button"
        {...guard(!ready || scale >= ZOOM_STEPS[ZOOM_STEPS.length - 1], onZoomIn)}
        aria-label="Zoom in"
        title="Zoom in"
      >
        +
      </button>

      {canFullscreen && (
        <button
          type="button"
          className="ptk-button"
          onClick={onToggleFullscreen}
          aria-label={fullscreen ? "Exit full screen" : "Full screen"}
          title={fullscreen ? "Exit full screen" : "Full screen"}
        >
          {fullscreen ? "✕" : "⛶"}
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
            <DownloadIcon />
          </a>
        ) : (
          <a className="ptk-button ptk-download" href={downloadUrl} download={downloadName ?? true}>
            Download
          </a>
        ))}
    </div>
  );
}
