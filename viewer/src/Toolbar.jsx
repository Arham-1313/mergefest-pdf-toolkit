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
    <div className={compact ? "ptk-toolbar ptk-toolbar-compact" : "ptk-toolbar"}>
      <button
        type="button"
        className="ptk-button"
        onClick={onPrevious}
        disabled={!ready || page <= 1}
        aria-label="Previous page"
        title="Previous page"
      >
        ‹
      </button>
      <span className="ptk-page-number">{ready ? `${page} / ${pageCount}` : "–"}</span>
      <button
        type="button"
        className="ptk-button"
        onClick={onNext}
        disabled={!ready || page >= pageCount}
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
        onClick={onZoomOut}
        disabled={!ready || scale <= ZOOM_STEPS[0]}
        aria-label="Zoom out"
        title="Zoom out"
      >
        −
      </button>
      <span className="ptk-zoom">{ready ? `${Math.round(scale * 100)}%` : ""}</span>
      <button
        type="button"
        className="ptk-button"
        onClick={onZoomIn}
        disabled={!ready || scale >= ZOOM_STEPS[ZOOM_STEPS.length - 1]}
        aria-label="Zoom in"
        title="Zoom in"
      >
        +
      </button>
      <button
        type="button"
        className="ptk-button ptk-fit-page"
        onClick={onFitPage}
        disabled={!ready}
        aria-label="Fit page"
        title="Fit page"
      >
        {compact ? "Fit" : "Fit Page"}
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
