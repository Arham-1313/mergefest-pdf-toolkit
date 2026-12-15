import React, { useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  currentPage,
  fitWidth,
  layoutPages,
  PAGE_GAP,
  pagesNear,
  visiblePageRect,
  zoomIn,
  zoomOut,
} from "./layout.js";
import PdfPage from "./PdfPage.jsx";
import Toolbar from "./Toolbar.jsx";
import useDocument from "./useDocument.js";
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

export default function PdfViewer(props) {
  // A new URL starts again from scratch: zoom, page and scroll position.
  return <Viewer key={props.url} {...props} />;
}

function Viewer({ url, title, fileName, initialPage = 1, onPageChange, className, style }) {
  const { pdf, error } = useDocument(url);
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

  const [scale, setScale] = useState(null);
  const [scroll, setScroll] = useState({ top: 0, left: 0 });
  const [page, setPage] = useState(1);
  // The page to scroll to once the pages are laid out: initialPage when a
  // document opens, and the current page after zooming.
  const pendingPage = useRef(initialPage);

  // Pages fit the viewer's width until the reader picks a zoom level.
  const startScale = pageSizes && view.width > 0 ? fitWidth(pageSizes[0].width, view.width) : 1;
  const activeScale = pageSizes ? (scale ?? startScale) : null;

  const layout = useMemo(
    () => (pageSizes && activeScale ? layoutPages(pageSizes, activeScale) : []),
    [pageSizes, activeScale],
  );
  const viewWidth = view.width || FALLBACK_VIEW_WIDTH;
  const viewHeight = view.height || FALLBACK_VIEW_HEIGHT;
  const nearby = pagesNear(layout, scroll.top, viewHeight);
  const contentWidth = layout.reduce((max, box) => Math.max(max, box.width), viewWidth);
  const viewportRect = {
    left: scroll.left,
    top: scroll.top,
    width: viewWidth,
    height: viewHeight,
  };

  function changePage(number) {
    if (number === page) return;
    setPage(number);
    if (onPageChange) onPageChange(number);
  }

  function scrollToPage(number) {
    const target = Math.min(Math.max(number, 1), layout.length);
    scrollRef.current.scrollTop = layout[target - 1].top - PAGE_GAP;
    changePage(target);
  }

  function handleScroll(event) {
    const { scrollTop: top, scrollLeft: left } = event.currentTarget;
    setScroll({ top, left });
    changePage(currentPage(layout, top, viewHeight));
  }

  function handleZoom(newScale) {
    pendingPage.current = page;
    setScale(newScale);
  }

  // Only moves the scroll position. The scroll event that follows updates
  // the page number.
  useLayoutEffect(() => {
    if (layout.length === 0 || pendingPage.current === null) return;
    const target = Math.min(Math.max(pendingPage.current, 1), layout.length);
    pendingPage.current = null;
    scrollRef.current.scrollTop = layout[target - 1].top - PAGE_GAP;
  }, [layout]);

  let content;
  if (error) {
    content = (
      <div className="ptk-message" role="alert">
        Couldn&apos;t open this PDF. {error.message}
      </div>
    );
  } else if (layout.length === 0) {
    content = <div className="ptk-message">Loading…</div>;
  } else {
    content = (
      <div className="ptk-pages" style={{ paddingTop: PAGE_GAP }}>
        {layout.map((box, i) => {
          const isVisible = nearby.includes(i + 1);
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
              number={i + 1}
              width={box.width}
              height={box.height}
              scale={activeScale}
              visible={isVisible}
              tile={tile}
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
        fileName={fileName}
        onPrevious={() => scrollToPage(page - 1)}
        onNext={() => scrollToPage(page + 1)}
        onZoomIn={() => handleZoom(zoomIn(activeScale))}
        onZoomOut={() => handleZoom(zoomOut(activeScale))}
      />
      <div className="ptk-scroll" ref={scrollRef} onScroll={handleScroll}>
        {content}
      </div>
    </div>
  );
}
