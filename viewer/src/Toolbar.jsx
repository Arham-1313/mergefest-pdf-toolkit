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
    <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
      <path d="M12 3v12m-5-5 5 5 5-5M5 17v4h14v-4" />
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

// Only whole numbers count. Anything else puts the current page back.
const WHOLE_NUMBER = /^\s*-?\d+\s*$/;
let nextPageBoxId = 0;

function PageBox({ page, pageCount, onGoToPage }) {
  const [draft, setDraft] = React.useState(null);
  const input = React.useRef(null);
  // useId needs React 18, and the viewer still supports 16.8.
  const [labelId] = React.useState(() => `ptk-page-label-${(nextPageBoxId += 1)}`);

  // After Enter or Escape the box keeps focus and shows the page again,
  // selected, so the next number can be typed straight over it.
  React.useEffect(() => {
    if (draft === null && document.activeElement === input.current) input.current.select();
  }, [draft, page]);

  function done(jump) {
    if (jump && WHOLE_NUMBER.test(draft ?? "")) onGoToPage(Number(draft));
    setDraft(null);
  }

  return (
    <span className="ptk-page-number">
      <input
        ref={input}
        className="ptk-page-input"
        type="text"
        inputMode="numeric"
        aria-label="Page"
        aria-describedby={labelId}
        size={String(pageCount).length}
        // viewer.css sizes the box from this, in digit widths, because the
        // width `size` gives depends on the font's widest character.
        style={{ "--ptk-page-digits": String(pageCount).length }}
        value={draft ?? String(page)}
        onFocus={(event) => event.currentTarget.select()}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") done(true);
          if (event.key === "Escape") done(false);
        }}
        onBlur={() => setDraft(null)}
      />
      <span aria-hidden="true">{` / ${pageCount}`}</span>
      <span id={labelId} hidden>{`Page ${page} of ${pageCount}`}</span>
    </span>
  );
}

export default function Toolbar({
  title,
  compact = false,
  page,
  pageCount,
  scale,
  downloadUrl,
  // With a fillable viewer, the form's Fill in and Download buttons, which
  // take the place of the plain download link.
  formButtons,
  fullscreen,
  canFullscreen,
  fileName,
  onPrevious,
  onNext,
  onGoToPage,
  onZoomIn,
  onZoomOut,
  onFitPage,
  onToggleFullscreen,
  dimmed = false,
  onToggleDim,
  // The contents button, which only a PDF with an outline gets.
  hasContents = false,
  contentsOpen = false,
  contentsId,
  contentsButtonRef,
  onToggleContents,
}) {
  const ready = pageCount > 0;
  const downloadName = sanitizeFileName(fileName);

  return (
    <div
      className={[
        "ptk-toolbar",
        compact && "ptk-toolbar-compact",
        formButtons && "ptk-toolbar-fillable",
        hasContents && "ptk-toolbar-contents",
      ]
        .filter(Boolean)
        .join(" ")}
      role="toolbar"
      aria-label="PDF controls"
    >
      {hasContents && (
        // Not in the page controls: on a narrow phone their buttons are hidden, and the
        // contents are most wanted there.
        <div className="ptk-toolbar-group">
          {/* A toggle keeps its name; aria-expanded says whether the contents are open. */}
          <button
            type="button"
            ref={contentsButtonRef}
            className="ptk-button ptk-contents-toggle-button"
            onClick={onToggleContents}
            aria-expanded={contentsOpen ? "true" : "false"}
            aria-controls={contentsId}
            aria-label="Contents"
            title="Contents"
          >
            <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
              <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" />
            </svg>
          </button>
        </div>
      )}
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
        {ready ? (
          <PageBox page={page} pageCount={pageCount} onGoToPage={onGoToPage} />
        ) : (
          <span className="ptk-page-number" aria-hidden="true">
            –
          </span>
        )}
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
          {...guard(!ready, onFitPage)}
          aria-label="Fit page"
          title="Fit page"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="M4 3h16v18H4zM9 8H7v2M15 8h2v2M7 14v2h2M17 14v2h-2" />
          </svg>
        </button>
      </div>

      {onToggleDim && (
        // A toggle keeps its name; aria-pressed says whether it's on.
        <button
          type="button"
          className="ptk-button ptk-dim"
          onClick={onToggleDim}
          aria-pressed={dimmed ? "true" : "false"}
          aria-label="Dim pages"
          title="Dim pages"
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
          </svg>
        </button>
      )}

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

      {formButtons
        ? formButtons({ compact, ready, downloadName, downloadIcon: <DownloadIcon /> })
        : downloadUrl &&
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
            <a
              className="ptk-button ptk-download"
              href={downloadUrl}
              download={downloadName ?? true}
            >
              <DownloadIcon />
              Download
            </a>
          ))}
    </div>
  );
}
