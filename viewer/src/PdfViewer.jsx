import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  captureAnchor,
  contentSize,
  currentPage,
  fitWidth,
  layoutPages,
  PAGE_GAP,
  pagesNear,
  restoreAnchor,
  visiblePageRect,
  zoomIn,
  zoomOut,
  zoomStep,
} from "./layout.js";
import PdfPage from "./PdfPage.jsx";
import Toolbar from "./Toolbar.jsx";
import useDocument, { isMissingWorkerError, MISSING_WORKER_MESSAGE } from "./useDocument.js";
import useDocumentTitle from "./useDocumentTitle.js";
import useElementSize from "./useElementSize.js";
import usePageSizes from "./usePageSizes.js";

// Used before the viewer has been measured, e.g. in tests.
const FALLBACK_VIEW_WIDTH = 800;
const FALLBACK_VIEW_HEIGHT = 800;
// Below these viewer widths the toolbar drops the zoom percentage and shows
// Download as an icon. The full toolbar needs about 380px, and a title needs
// room on top of that to be readable.
const COMPACT_BELOW = 400;
const COMPACT_WITH_TITLE_BELOW = 520;
// Text layers are built for this many pages either side of the ones on
// screen. Text is cheap next to a canvas, and it lets a screen reader read on
// past the pages that are drawn.
const TEXT_PAGES_AROUND = 3;

/** The pages whose text is loaded: from..to, plus a page that has focus. */
export function textWindow(nearby, pageCount, focused) {
  if (!nearby.length) return { from: 0, to: -1, focused };
  return {
    from: Math.max(1, nearby[0] - TEXT_PAGES_AROUND),
    to: Math.min(pageCount, nearby[nearby.length - 1] + TEXT_PAGES_AROUND),
    focused,
  };
}

const pagesLabel = (count) => `${count} ${count === 1 ? "page" : "pages"}`;

export default function PdfViewer(props) {
  // A new URL starts again from scratch: zoom, page and scroll position.
  return <Viewer key={props.url} {...props} />;
}

// Read back what the browser actually accepted, including pixel rounding.
function readScroll(el) {
  return { scrollTop: el.scrollTop, scrollLeft: el.scrollLeft };
}

function DownloadProgress({ progress }) {
  const known = progress.percent !== null;
  const text = known ? `Downloading… ${progress.percent}%` : `Downloaded ${progress.mb} MB`;
  return (
    <div className="ptk-message">
      <div
        className="ptk-progress"
        role="progressbar"
        aria-label="Downloading the PDF"
        aria-valuemin={known ? 0 : undefined}
        aria-valuemax={known ? 100 : undefined}
        aria-valuenow={known ? progress.percent : undefined}
        aria-valuetext={text}
      >
        <div
          className={known ? "ptk-progress-bar" : "ptk-progress-bar ptk-progress-unknown"}
          style={known ? { width: `${progress.percent}%` } : undefined}
        />
      </div>
      <div aria-hidden="true">{text}</div>
    </div>
  );
}

function Viewer({
  url,
  title,
  fileName,
  initialPage = 1,
  focusPage = null,
  highlights = [],
  onPageChange,
  theme = "auto",
  className,
  style,
  regionLabel = "Pages",
}) {
  const { pdf, error, progress, retry } = useDocument(url);
  const pageSizes = usePageSizes(pdf);
  const shownTitle = useDocumentTitle(pdf, title);
  const viewerRef = useRef(null);
  const scrollRef = useRef(null);
  const view = useElementSize(scrollRef);
  // The toolbar adapts to the viewer's width, not the window's: an app may
  // put the viewer in a narrow column on a wide screen.
  const viewer = useElementSize(viewerRef);
  const compact =
    viewer.width > 0 && viewer.width < (shownTitle ? COMPACT_WITH_TITLE_BELOW : COMPACT_BELOW);

  const [zoom, setZoom] = useState(null);
  const [scroll, setScroll] = useState({ scrollTop: 0, scrollLeft: 0 });
  const [page, setPage] = useState(1);
  const pageRef = useRef(1);
  const firstPage = useRef(initialPage);
  const alignInitialPage = useRef(initialPage > 1);
  const committed = useRef(null);
  // The page that has keyboard or screen reader focus keeps its text loaded.
  const [focusedPage, setFocusedPage] = useState(null);

  // What the polite live region says. `count` makes the same words count as
  // a change, so "Page 2 of 5" is read again after going away and back.
  const [announcement, setAnnouncement] = useState({ text: "", count: 0 });
  const announce = useCallback(
    (text) => setAnnouncement((previous) => ({ text, count: previous.count + 1 })),
    [],
  );

  const [fullscreen, setFullscreen] = useState(false);
  const canFullscreen = typeof document !== "undefined" && Boolean(document.fullscreenEnabled);

  useEffect(() => {
    function handleFullscreenChange() {
      setFullscreen(document.fullscreenElement === viewerRef.current);
    }
    document.addEventListener("fullscreenchange", handleFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", handleFullscreenChange);
  }, []);

  function toggleFullscreen() {
    if (!viewerRef.current) return;
    if (document.fullscreenElement === viewerRef.current) {
      if (document.exitFullscreen) document.exitFullscreen();
    } else if (viewerRef.current.requestFullscreen) {
      viewerRef.current.requestFullscreen();
    }
  }

  const startScale =
    pageSizes?.length && view.width > 0 ? fitWidth(pageSizes[0].width, view.width) : 1;
  const activeScale = pageSizes?.length ? (zoom?.scale ?? startScale) : null;
  const layout = useMemo(
    () => (pageSizes && activeScale ? layoutPages(pageSizes, activeScale) : []),
    [pageSizes, activeScale],
  );
  const viewWidth = view.width || FALLBACK_VIEW_WIDTH;
  const viewHeight = view.height || FALLBACK_VIEW_HEIGHT;
  const nearby = pagesNear(layout, scroll.scrollTop, viewHeight);
  const { width: contentWidth } = contentSize(layout, viewWidth);
  const viewportRect = {
    left: scroll.scrollLeft,
    top: scroll.scrollTop,
    width: viewWidth,
    height: viewHeight,
  };

  const changePage = useCallback(
    (number) => {
      if (pageRef.current === number) return;
      pageRef.current = number;
      setPage(number);
      onPageChange?.(number);
    },
    [onPageChange],
  );

  function scrollToPage(number, { say = false } = {}) {
    alignInitialPage.current = false;
    const el = scrollRef.current;
    if (!el || !layout.length) return;
    const target = Math.min(Math.max(number, 1), layout.length);
    if (say) announce(`Page ${target} of ${layout.length}`);
    el.scrollTop = layout[target - 1].top - PAGE_GAP;
    if (committed.current) {
      Object.assign(committed.current, readScroll(el), { anchor: null });
    }
    setScroll(readScroll(el));
    changePage(target);
  }

  function recordScroll(el) {
    const previous = committed.current;
    if (!previous) return;
    // Resizing can clamp scroll offsets before ResizeObserver delivers the new size.
    if (el.clientWidth !== previous.width || el.clientHeight !== previous.height) return;
    const { scrollTop: top, scrollLeft: left } = el;
    // Programmatic moves were recorded synchronously. Ignore their queued events.
    if (top === previous.scrollTop && left === previous.scrollLeft) return;
    alignInitialPage.current = false;
    const movedVertically = top !== previous.scrollTop;
    previous.scrollTop = top;
    previous.scrollLeft = left;
    previous.anchor = null;
    setScroll({ scrollTop: top, scrollLeft: left });
    if (movedVertically) changePage(currentPage(layout, top, viewHeight));
  }

  function handleZoom(next) {
    if (!activeScale || next === activeScale) return;
    // A wheel or touch scroll may already have moved the DOM while its
    // scroll event is still queued. Read it before React changes the layout.
    if (scrollRef.current) recordScroll(scrollRef.current);
    const origin = zoom?.origin ?? activeScale;
    const scale = zoomStep(activeScale, next, origin);
    setZoom({ origin, scale });
    announce(`Zoom ${Math.round(scale * 100)}%`);
  }

  // Said once the document has loaded: its title, if it has one, and its length.
  const pageCount = layout.length;
  const announcedLoad = useRef(false);
  useEffect(() => {
    if (announcedLoad.current || !pageCount) return;
    announcedLoad.current = true;
    announce(shownTitle ? `${shownTitle}, ${pagesLabel(pageCount)}` : pagesLabel(pageCount));
  }, [pageCount, shownTitle, announce]);

  // A "Go to page" placeholder: show that page, then carry on reading from it.
  function goToPage(number) {
    scrollToPage(number);
    setFocusedPage(number);
  }

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el || !layout.length) return;
    const { width, height } = view;
    const previous = committed.current;
    // Keep the last valid geometry while the viewer is hidden.
    if (previous && (!width || !height) && previous.width && previous.height) return;
    if (previous?.layout === layout && previous.width === width && previous.height === height)
      return;

    let anchor = null;
    if (!previous || !previous.width || !previous.height || alignInitialPage.current) {
      const target = Math.min(Math.max(firstPage.current, 1), layout.length);
      el.scrollTop = layout[target - 1].top - PAGE_GAP;
      changePage(target);
    } else {
      // Keep the unrounded anchor across consecutive layout changes. Only a
      // reader scroll or explicit navigation starts a new reading position.
      anchor = previous.anchor ?? captureAnchor(previous.layout, previous);
      const target = restoreAnchor(layout, anchor, view);
      el.scrollTop = target.scrollTop;
      el.scrollLeft = target.scrollLeft;
    }
    committed.current = { layout, width, height, ...readScroll(el), anchor };
    setScroll(readScroll(el));
  }, [layout, view, changePage]);

  const lastFocusPageRef = useRef(null);
  useLayoutEffect(() => {
    if (!focusPage || layout.length === 0) return;
    if (lastFocusPageRef.current === focusPage) return;
    lastFocusPageRef.current = focusPage;
    const target = Math.min(Math.max(focusPage, 1), layout.length);
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = layout[target - 1].top - PAGE_GAP;
      if (committed.current) {
        Object.assign(committed.current, readScroll(el), { anchor: null });
      }
      setScroll(readScroll(el));
    }
  }, [focusPage, layout]);

  let content;
  if (error) {
    const missingWorker = isMissingWorkerError(error);
    content = (
      <div className="ptk-message">
        <div role="alert">
          {missingWorker ? MISSING_WORKER_MESSAGE : `Couldn't open this PDF. ${error.message}`}
        </div>
        {/* Trying again can't fix a missing worker setting, so no button for that. */}
        {!missingWorker && (
          <button type="button" className="ptk-button ptk-retry" onClick={retry}>
            Try again
          </button>
        )}
      </div>
    );
  } else if (progress) {
    content = <DownloadProgress progress={progress} />;
  } else if (layout.length === 0) {
    content = <div className="ptk-message">Loading…</div>;
  } else {
    const loaded = textWindow(nearby, layout.length, focusedPage);
    content = (
      <div className="ptk-pages" style={{ paddingTop: PAGE_GAP }}>
        {layout.map((box, i) => {
          const isVisible = nearby.includes(i + 1);
          const number = i + 1;
          const hasText =
            (number >= loaded.from && number <= loaded.to) || number === loaded.focused;
          // Only the pages right next to the loaded ones need a way in.
          const isEdge = number === loaded.from - 1 || number === loaded.to + 1;
          const pageLeft = Math.max(0, Math.floor((contentWidth - box.width) / 2));
          const tile = isVisible
            ? visiblePageRect(
                { left: pageLeft, top: box.top, width: box.width, height: box.height },
                viewportRect,
              )
            : null;
          return (
            <PdfPage
              key={i + 1}
              pdf={pdf}
              number={number}
              pageCount={layout.length}
              width={box.width}
              height={box.height}
              scale={activeScale}
              visible={isVisible}
              textVisible={hasText}
              placeholder={hasText ? null : isEdge ? "button" : "plain"}
              onGoToPage={goToPage}
              onFocusPage={setFocusedPage}
              tile={tile}
              highlights={highlights.filter((h) => h.page === i + 1)}
              style={{ marginBottom: PAGE_GAP }}
            />
          );
        })}
      </div>
    );
  }

  return (
    <div
      ref={viewerRef}
      className={className ? `ptk-viewer ${className}` : "ptk-viewer"}

      data-theme={theme}
      style={style}
      role={shownTitle ? "region" : undefined}
      aria-label={shownTitle || undefined}
    >
      <Toolbar
        title={shownTitle}
        compact={compact}
        page={page}
        pageCount={layout.length}
        scale={activeScale}
        downloadUrl={url}
        fullscreen={fullscreen}
        canFullscreen={canFullscreen}
        fileName={fileName}
        onPrevious={() => scrollToPage(page - 1, { say: true })}
        onNext={() => scrollToPage(page + 1, { say: true })}
        onZoomIn={() => handleZoom(zoomIn(activeScale))}
        onZoomOut={() => handleZoom(zoomOut(activeScale))}
        onToggleFullscreen={toggleFullscreen}
      />
      <div
        className="ptk-scroll"
        ref={scrollRef}
        onScroll={(event) => recordScroll(event.currentTarget)}
        style={{ overflowAnchor: "none" }}
        // Focusable so the pages can be scrolled with the arrow keys.
        tabIndex={0}
        role="region"
        aria-label={regionLabel}
      >
        {content}
      </div>
      <div className="ptk-visually-hidden" role="status">
        {announcement.text}
        {/* Alternating this makes a repeat of the same words a change. */}
        {announcement.count % 2 ? "\u00a0" : ""}
      </div>
    </div>
  );
}
