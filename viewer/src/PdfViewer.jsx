import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  captureAnchor,
  contentSize,
  currentPage,
  fitPage,
  fitWidth,
  layoutPages,
  normalizeInitialZoom,
  PAGE_GAP,
  pagesNear,
  restoreAnchor,
  pinchMetrics,
  pinchScale,
  visiblePageRect,
  wheelZoomScale,
  zoomIn,
  zoomOut,
  zoomStep,
  wholePage,
} from "./layout.js";
import DimFilter from "./DimFilter.jsx";
import { saveDimPages, useDimPagesChoice, useThemeIsDark } from "./dimPages.js";
import PdfPage from "./PdfPage.jsx";
import SignatureBadge from "./SignatureBadge.jsx";
import Toolbar from "./Toolbar.jsx";
import Contents from "./Contents.jsx";
import useDocument, { isMissingWorkerError, MISSING_WORKER_MESSAGE } from "./useDocument.js";
import useDocumentTitle from "./useDocumentTitle.js";
import useElementSize from "./useElementSize.js";
import useForm from "./useForm.js";
import useOutline from "./useOutline.js";
import usePageSizes from "./usePageSizes.js";
import { resolveDestination } from "./links.js";
import { openByDefault } from "./outline.js";

// Used before the viewer has been measured, e.g. in tests.
const FALLBACK_VIEW_WIDTH = 800;
const FALLBACK_VIEW_HEIGHT = 800;
// Below these viewer widths the toolbar drops the zoom percentage and shows
// Download as an icon. The full toolbar needs about 475px, and a title needs
// room on top of that to be readable. A fillable viewer's toolbar also has
// Fill in, which needs about 85px more with its label.
const COMPACT_BELOW = 480;
const COMPACT_WITH_TITLE_BELOW = 520;
const FILL_IN_LABEL_WIDTH = 90;
// The contents button is about this wide, with its gap.
const CONTENTS_BUTTON_WIDTH = 40;
// Below this viewer width the contents cover the pages, instead of sitting
// beside them, so that no sliver of a page is left next to them.
const CONTENTS_OVERLAY_BELOW = 560;
// Text layers are built for this many pages either side of the ones on
// screen. Text is cheap next to a canvas, and it lets a screen reader read on
// past the pages that are drawn.
const TEXT_PAGES_AROUND = 3;
const WHEEL_ZOOM_COMMIT_MS = 150;

/** The pages whose text is loaded: from..to, plus a page that has focus. */
export function textWindow(nearby, pageCount, focused) {
  if (!nearby.length) return { from: 0, to: -1, focused };
  return {
    from: Math.max(1, nearby[0] - TEXT_PAGES_AROUND),
    to: Math.min(pageCount, nearby[nearby.length - 1] + TEXT_PAGES_AROUND),
    focused,
  };
}

let nextFilterId = 0;
let nextContentsPanelId = 0;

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
  document: externalDocument,
  title,
  fileName,
  initialPage = 1,
  initialZoom = "fit-width",
  focusPage = null,
  highlights = [],
  onPageChange,
  onZoomChange,
  theme = "auto",
  // Whether pages start dimmed. Unset, they're dimmed when the theme is dark.
  // Once the reader uses the toolbar button, their choice is kept instead.
  dimPages,
  className,
  style,
  regionLabel = "Pages",
  fillable = false,
  // The `signature` object of the document from the API.
  signature,
}) {
  // A document handed in, as PdfCompare does, was opened for viewing only.
  // Filling in needs the viewer to open the file itself, so that PDF.js never
  // evaluates code from it (see pdfjs.js), so such a document isn't filled in.
  const canFill = Boolean(fillable) && !externalDocument;
  const ownDocument = useDocument(externalDocument ? null : url, canFill);
  const { pdf, error, progress, retry } = externalDocument || ownDocument;
  const { form, error: formError, retry: retryForm } = useForm(pdf, canFill, url);
  // An XFA-only form has no fields PDF.js can fill in, so it's shown as it is.
  const fillableForm = form && !form.xfaOnly ? form : undefined;
  const formPending = canFill && pdf && !form && !formError;
  const pageSizes = usePageSizes(pdf);
  const shownTitle = useDocumentTitle(pdf, title);
  const viewerRef = useRef(null);
  const scrollRef = useRef(null);
  const view = useElementSize(scrollRef);
  // The toolbar adapts to the viewer's width, not the window's: an app may
  // put the viewer in a narrow column on a wide screen.
  const viewer = useElementSize(viewerRef);
  const outline = useOutline(pdf);
  const compact =
    viewer.width > 0 &&
    viewer.width <
      (shownTitle ? COMPACT_WITH_TITLE_BELOW : COMPACT_BELOW) +
        (fillableForm ? FILL_IN_LABEL_WIDTH : 0) +
        (outline ? CONTENTS_BUTTON_WIDTH : 0);

  // The outline the contents were opened for, so another document starts with them closed.
  const [contentsFor, setContentsFor] = useState(null);
  // Which entries are open, for the outline they were chosen in.
  const [openEntries, setOpenEntries] = useState({ outline: null, ids: null });
  const contentsButton = useRef(null);
  // useId needs React 18, and the viewer still supports 16.8.
  const [contentsId] = useState(() => `ptk-contents-panel-${(nextContentsPanelId += 1)}`);
  const contentsShown = Boolean(outline) && contentsFor === outline;
  const contentsOverlay = viewer.width > 0 && viewer.width < CONTENTS_OVERLAY_BELOW;
  const expandedEntries = useMemo(
    () =>
      openEntries.outline === outline && openEntries.ids
        ? openEntries.ids
        : new Set(outline ? openByDefault(outline) : []),
    [openEntries, outline],
  );

  const parsedInitialZoom = normalizeInitialZoom(initialZoom);
  const isFitWidthMode = parsedInitialZoom === "fit-width";
  const [zoom, setZoom] = useState(() =>
    isFitWidthMode ? null : { scale: parsedInitialZoom, origin: parsedInitialZoom },
  );
  const [scroll, setScroll] = useState({ scrollTop: 0, scrollLeft: 0 });
  const [page, setPage] = useState(1);
  const [gesturePreview, setGesturePreview] = useState(null);
  const pageRef = useRef(1);
  const firstPage = useRef(wholePage(initialPage));
  const alignInitialPage = useRef(wholePage(initialPage) > 1);
  // Set by Fit page: the page to bring to the top once the new layout is drawn.
  const fitAlignPage = useRef(null);
  const committed = useRef(null);
  const touchPoints = useRef(new Map());
  const pinchSession = useRef(null);
  const wheelSession = useRef(null);
  const wheelTimer = useRef(null);
  // The page that has keyboard or screen reader focus keeps its text loaded.
  const [focusedPage, setFocusedPage] = useState(null);

  // What the polite live region says. `count` makes the same words count as
  // a change, so "Page 2 of 5" is read again after going away and back.
  const [announcement, setAnnouncement] = useState({ text: "", count: 0 });
  const announce = useCallback(
    (text) => setAnnouncement((previous) => ({ text, count: previous.count + 1 })),
    [],
  );

  const themeIsDark = useThemeIsDark(theme);
  const readerDims = useDimPagesChoice();
  const dimmed = readerDims ?? (typeof dimPages === "boolean" ? dimPages : themeIsDark);
  // useId needs React 18, and the viewer still supports 16.8.
  const [filterId] = useState(() => `ptk-dim-pages-${(nextFilterId += 1)}`);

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

  const fitScale =
    pageSizes?.length && view.width > 0 ? fitWidth(pageSizes[0].width, view.width) : 1;
  const startScale = isFitWidthMode ? fitScale : parsedInitialZoom;
  const activeScale = pageSizes?.length
    ? (zoom?.scale ?? (isFitWidthMode ? fitScale : startScale))
    : null;
  const displayScale = gesturePreview ? gesturePreview.scale : activeScale;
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

  function scrollToPage(number, { say = false, offsetY = 0, offsetX = null } = {}) {
    alignInitialPage.current = false;
    const el = scrollRef.current;
    if (!el || !layout.length) return;
    const target = Math.min(Math.max(wholePage(number), 1), layout.length);
    if (say) announce(`Page ${target} of ${layout.length}`);
    el.scrollTop = layout[target - 1].top - PAGE_GAP + offsetY;
    if (offsetX !== null) {
      const box = layout[target - 1];
      const pageLeft = Math.max(0, Math.floor((contentWidth - box.width) / 2));

      el.scrollLeft = pageLeft + offsetX;
    }
    if (committed.current) {
      Object.assign(committed.current, readScroll(el), {
        anchor: null,
        focus: null,
        restoreFocus: null,
      });
    }
    setScroll(readScroll(el));
    changePage(target);
  }
  async function goToDestination(destination) {
    try {
      const resolved = await resolveDestination(pdf, destination);

      if (!resolved) return false;

      const { pageNumber, type, args } = resolved;

      const targetPage = await pdf.getPage(pageNumber);
      const viewport = targetPage.getViewport({
        scale: activeScale,
      });

      let offsetY = 0;
      let x = null;
      let y = null;

      switch (type) {
        case "XYZ":
          [x, y] = args;
          break;

        case "FitH":
        case "FitBH":
          [y] = args;
          break;

        case "FitV":
        case "FitBV":
          [x] = args;
          break;

        case "FitR":
          x = args[0];
          y = args[3];
          break;
      }

      const [a, b, c, d, e, f] = viewport.transform;

      let offsetX = null;

      if (Number.isFinite(x)) {
        offsetX = a * x + c * (y ?? viewport.viewBox[3]) + e;
      }

      if (Number.isFinite(y) || Number.isFinite(x)) {
        offsetY = b * (x ?? 0) + d * (y ?? viewport.viewBox[3]) + f;
      }

      scrollToPage(pageNumber, {
        say: true,
        offsetY,
        offsetX,
      });
      return true;
    } catch (error) {
      console.error("Could not open PDF destination:", error);
      return false;
    }
  }

  function closeContents() {
    setContentsFor(null);
    // The panel had focus, which would otherwise be lost with it.
    contentsButton.current?.focus();
  }

  function toggleEntry(id) {
    const ids = new Set(expandedEntries);
    if (!ids.delete(id)) ids.add(id);
    setOpenEntries({ outline, ids });
  }

  async function openEntry(entry) {
    if (!(await goToDestination(entry.dest))) {
      // An entry whose destination is broken is only that entry's problem.
      announce(`Couldn't open ${entry.title}`);
      return;
    }
    // Over the pages, the contents have done their job once you've chosen.
    if (contentsOverlay) closeContents();
  }

  // Fit the page being read in the view, and show all of it from its top edge.
  function handleFitPage() {
    const el = scrollRef.current;
    if (!el || !pageSizes?.length || !activeScale) return;
    clearWheelSession();
    pinchSession.current = null;
    setGesturePreview(null);

    const visible = currentPage(layout, el.scrollTop, viewHeight);
    const size = pageSizes[visible - 1];
    if (!size) return;
    const scale = fitPage(size.width, size.height, viewWidth, viewHeight);
    announce(`Fit page, zoom ${Math.round(scale * 100)}%`);

    if (Math.abs(scale - activeScale) < 1e-4) {
      scrollToPage(visible);
      return;
    }
    fitAlignPage.current = visible;
    setZoom({ origin: scale, scale });
    onZoomChange?.(scale);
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
    previous.focus = null;
    previous.restoreFocus = null;
    setScroll({ scrollTop: top, scrollLeft: left });
    if (movedVertically) changePage(currentPage(layout, top, viewHeight));
  }

  const clearWheelSession = useCallback(() => {
    if (wheelTimer.current !== null) {
      clearTimeout(wheelTimer.current);
      wheelTimer.current = null;
    }
    wheelSession.current = null;
  }, []);

  const applyZoomAt = useCallback(
    (
      next,
      { captureFocus = null, restoreFocus = captureFocus, stepToOrigin = false, say = false } = {},
    ) => {
      if (!activeScale) return;
      if (scrollRef.current) recordScroll(scrollRef.current);
      const origin = zoom?.origin ?? activeScale;
      const targetScale = stepToOrigin ? zoomStep(activeScale, next, origin) : next;
      if (Math.abs(targetScale - activeScale) < 1e-4) return;
      const previous = committed.current;
      if (previous && previous.layout.length) {
        const sameFocus =
          captureFocus &&
          previous.focus &&
          previous.focus.x === captureFocus.x &&
          previous.focus.y === captureFocus.y;
        if (!sameFocus) {
          previous.anchor = captureAnchor(
            previous.layout,
            captureFocus
              ? { ...previous, focusX: captureFocus.x, focusY: captureFocus.y }
              : previous,
          );
          previous.focus = captureFocus;
        }
        previous.restoreFocus = restoreFocus;
      }
      setZoom({ origin, scale: targetScale });
      onZoomChange?.(targetScale);
      if (say) announce(`Zoom ${Math.round(targetScale * 100)}%`);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [activeScale, zoom, layout, viewHeight, changePage, announce, onZoomChange],
  );

  function handleZoom(next) {
    clearWheelSession();
    pinchSession.current = null;
    setGesturePreview(null);
    if (!activeScale || next === activeScale) return;
    applyZoomAt(next, { stepToOrigin: true, say: true });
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

  const cancelPinchSession = useCallback(() => {
    if (!pinchSession.current) return;
    pinchSession.current = null;
    setGesturePreview(null);
  }, []);

  function commitPinchSession() {
    const session = pinchSession.current;
    if (!session) return;
    pinchSession.current = null;
    setGesturePreview(null);
    applyZoomAt(session.previewScale, {
      captureFocus: { x: session.startCenterX, y: session.startCenterY },
      restoreFocus: { x: session.currentCenterX, y: session.currentCenterY },
    });
  }

  function handlePointerDown(event) {
    if (event.pointerType !== "touch") return;
    const scroller = scrollRef.current;
    if (!scroller) return;
    touchPoints.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (touchPoints.current.size > 2) {
      cancelPinchSession();
      return;
    }
    if (touchPoints.current.size === 2 && activeScale) {
      clearWheelSession();
      const [p1, p2] = Array.from(touchPoints.current.values());
      const { distance, center } = pinchMetrics(p1, p2);
      if (distance <= 0) return;
      const rect = scroller.getBoundingClientRect();
      const startCenterX = center.x - rect.left;
      const startCenterY = center.y - rect.top;
      pinchSession.current = {
        startScale: activeScale,
        previewScale: activeScale,
        startDistance: distance,
        startCenterX,
        startCenterY,
        currentCenterX: startCenterX,
        currentCenterY: startCenterY,
        startScrollLeft: scroller.scrollLeft,
        startScrollTop: scroller.scrollTop,
      };
      setGesturePreview({
        scale: activeScale,
        ratio: 1,
        translateX: 0,
        translateY: 0,
        active: true,
      });
    }
  }

  function handlePointerMove(event) {
    if (event.pointerType !== "touch" || !touchPoints.current.has(event.pointerId)) return;
    touchPoints.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const session = pinchSession.current;
    if (!session || touchPoints.current.size !== 2) return;
    event.preventDefault();
    const scroller = scrollRef.current;
    if (!scroller) return;
    const [p1, p2] = Array.from(touchPoints.current.values());
    const { distance, center } = pinchMetrics(p1, p2);
    const rect = scroller.getBoundingClientRect();
    const currentCenterX = center.x - rect.left;
    const currentCenterY = center.y - rect.top;
    const nextScale = pinchScale(session.startScale, session.startDistance, distance);
    const ratio = nextScale / session.startScale;
    session.previewScale = nextScale;
    session.currentCenterX = currentCenterX;
    session.currentCenterY = currentCenterY;
    const translateX =
      session.startScrollLeft +
      currentCenterX -
      (session.startScrollLeft + session.startCenterX) * ratio;
    const translateY =
      session.startScrollTop +
      currentCenterY -
      (session.startScrollTop + session.startCenterY) * ratio;
    setGesturePreview({ scale: nextScale, ratio, translateX, translateY, active: true });
  }

  function handlePointerEnd(event) {
    if (event.pointerType !== "touch") return;
    touchPoints.current.delete(event.pointerId);
    if (!pinchSession.current) return;
    if (touchPoints.current.size > 1) cancelPinchSession();
    else commitPinchSession();
  }

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller) return undefined;

    function commitWheelSession() {
      const session = wheelSession.current;
      wheelTimer.current = null;
      wheelSession.current = null;
      setGesturePreview(null);
      if (!session) return;
      applyZoomAt(session.previewScale, {
        captureFocus: { x: session.startCursorX, y: session.startCursorY },
        restoreFocus: { x: session.cursorX, y: session.cursorY },
      });
    }

    function onWheel(event) {
      if ((!event.ctrlKey && !event.metaKey) || !activeScale) return;
      event.preventDefault();
      if (pinchSession.current) cancelPinchSession();
      const rect = scroller.getBoundingClientRect();
      const cursorX = event.clientX - rect.left;
      const cursorY = event.clientY - rect.top;
      if (!wheelSession.current) {
        wheelSession.current = {
          startScale: activeScale,
          previewScale: activeScale,
          startCursorX: cursorX,
          startCursorY: cursorY,
          cursorX,
          cursorY,
          startScrollLeft: scroller.scrollLeft,
          startScrollTop: scroller.scrollTop,
        };
      }
      const session = wheelSession.current;
      const nextScale = wheelZoomScale(session.previewScale, event.deltaY);
      const ratio = nextScale / session.startScale;
      session.previewScale = nextScale;
      session.cursorX = cursorX;
      session.cursorY = cursorY;
      const translateX =
        session.startScrollLeft +
        cursorX -
        (session.startScrollLeft + session.startCursorX) * ratio;
      const translateY =
        session.startScrollTop + cursorY - (session.startScrollTop + session.startCursorY) * ratio;
      setGesturePreview({ scale: nextScale, ratio, translateX, translateY, active: false });
      if (wheelTimer.current !== null) clearTimeout(wheelTimer.current);
      wheelTimer.current = setTimeout(commitWheelSession, WHEEL_ZOOM_COMMIT_MS);
    }

    function onTouchMove(event) {
      if (event.touches.length >= 2) event.preventDefault();
    }
    function onGesture(event) {
      event.preventDefault();
    }
    function onWindowBlur() {
      touchPoints.current.clear();
      cancelPinchSession();
      clearWheelSession();
      setGesturePreview(null);
    }

    scroller.addEventListener("wheel", onWheel, { passive: false });
    scroller.addEventListener("touchmove", onTouchMove, { passive: false });
    scroller.addEventListener("gesturestart", onGesture, { passive: false });
    scroller.addEventListener("gesturechange", onGesture, { passive: false });
    window.addEventListener("blur", onWindowBlur);
    return () => {
      scroller.removeEventListener("wheel", onWheel);
      scroller.removeEventListener("touchmove", onTouchMove);
      scroller.removeEventListener("gesturestart", onGesture);
      scroller.removeEventListener("gesturechange", onGesture);
      window.removeEventListener("blur", onWindowBlur);
      if (wheelTimer.current !== null) clearTimeout(wheelTimer.current);
    };
  }, [activeScale, applyZoomAt, cancelPinchSession, clearWheelSession]);

  // Clicking the pages lets the keyboard shortcuts work. A click on something
  // in a page that took focus itself, like a form field or added text, keeps
  // it there, so what's typed next goes in it.
  function focusPages(event) {
    const scroller = event.currentTarget;
    const focused = document.activeElement;
    if (focused && focused !== scroller && scroller.contains(focused)) return;
    scroller.focus();
  }

  function handleKeyDown(event) {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    // Something in a page used the key already: an arrow key moving added
    // text or a tick in Fill in mode, say.
    if (event.defaultPrevented) return;
    const target = event.target;

    // Ignore keyboard input from editable elements: form fields, the text
    // boxes Fill in adds, and anything contenteditable.
    if (
      target instanceof Element &&
      target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])")
    ) {
      return;
    }

    switch (event.key) {
      case "ArrowLeft":
      case "PageUp":
        event.preventDefault();
        scrollToPage(pageRef.current - 1);
        break;

      case "ArrowRight":
      case "PageDown":
        event.preventDefault();
        scrollToPage(pageRef.current + 1);
        break;

      case "Home":
        event.preventDefault();
        scrollToPage(1);
        break;

      case "End":
        event.preventDefault();
        scrollToPage(layout.length);
        break;

      case "+":
      case "=":
        event.preventDefault();
        if (activeScale) handleZoom(zoomIn(activeScale));
        break;

      case "-":
        event.preventDefault();
        if (activeScale) handleZoom(zoomOut(activeScale));
        break;

      default:
        break;
    }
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
    const fitTarget = fitAlignPage.current;
    fitAlignPage.current = null;
    if (fitTarget) {
      const target = Math.min(Math.max(fitTarget, 1), layout.length);
      el.scrollTop = layout[target - 1].top - PAGE_GAP;
      changePage(target);
    } else if (!previous || !previous.width || !previous.height || alignInitialPage.current) {
      const target = Math.min(Math.max(firstPage.current, 1), layout.length);
      el.scrollTop = layout[target - 1].top - PAGE_GAP;
      changePage(target);
    } else {
      // Keep the unrounded anchor across consecutive layout changes. Only a
      // reader scroll or explicit navigation starts a new reading position.
      anchor = previous.anchor ?? captureAnchor(previous.layout, previous);
      if (previous.restoreFocus) {
        anchor = {
          ...anchor,
          viewX: width > 0 ? previous.restoreFocus.x / width : 0.5,
          viewY: height > 0 ? previous.restoreFocus.y / height : 0.5,
        };
      }
      const target = restoreAnchor(layout, anchor, view);
      el.scrollTop = target.scrollTop;
      el.scrollLeft = target.scrollLeft;
    }
    committed.current = {
      layout,
      width,
      height,
      ...readScroll(el),
      anchor,
      focus: previous?.focus ?? null,
      restoreFocus: previous?.restoreFocus ?? null,
    };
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
  } else if (layout.length === 0 || formPending) {
    content = <div className="ptk-message">Loading…</div>;
  } else {
    const loaded = textWindow(nearby, layout.length, focusedPage);
    content = (
      <div
        className="ptk-pages"
        style={{
          paddingTop: PAGE_GAP,
          ...(gesturePreview
            ? {
                transformOrigin: "0 0",
                transform: `translate3d(${gesturePreview.translateX}px, ${gesturePreview.translateY}px, 0) scale(${gesturePreview.ratio})`,
                willChange: "transform",
              }
            : null),
        }}
      >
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
              scale={displayScale}
              layoutScale={activeScale}
              visible={isVisible}
              textVisible={hasText}
              placeholder={hasText ? null : isEdge ? "button" : "plain"}
              onGoToPage={goToPage}
              onGoToDestination={goToDestination}
              onFocusPage={setFocusedPage}
              tile={tile}
              highlights={highlights.filter((h) => h.page === i + 1)}
              dimmed={dimmed}
              filterId={filterId}
              style={{ marginBottom: PAGE_GAP }}
              form={fillableForm}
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
      data-dim-pages={dimmed ? "true" : undefined}
      style={dimmed ? { ...style, "--ptk-dim-filter": `url(#${filterId})` } : style}
      role={shownTitle ? "region" : undefined}
      aria-label={shownTitle || undefined}
    >
      <Toolbar
        title={shownTitle}
        compact={compact}
        page={page}
        pageCount={layout.length}
        scale={displayScale}
        downloadUrl={url}
        formButtons={
          fillableForm && ((props) => <fillableForm.ToolbarButtons url={url} {...props} />)
        }
        fullscreen={fullscreen}
        canFullscreen={canFullscreen}
        fileName={fileName}
        onPrevious={() => scrollToPage(page - 1, { say: true })}
        onNext={() => scrollToPage(page + 1, { say: true })}
        onGoToPage={(number) => scrollToPage(number, { say: true })}
        onZoomIn={() => handleZoom(zoomIn(activeScale))}
        onZoomOut={() => handleZoom(zoomOut(activeScale))}
        onFitPage={handleFitPage}
        onToggleFullscreen={toggleFullscreen}
        dimmed={dimmed}
        onToggleDim={() => saveDimPages(!dimmed)}
        hasContents={Boolean(outline)}
        contentsOpen={contentsShown}
        contentsId={contentsId}
        contentsButtonRef={contentsButton}
        onToggleContents={() => setContentsFor(contentsShown ? null : outline)}
      />
      <SignatureBadge signature={signature} />
      {form && <form.Bar />}
      {formError && (
        <div className="ptk-notice" role="status">
          <span>The form fields couldn&apos;t be loaded, so this PDF can only be read here.</span>
          <button type="button" className="ptk-notice-button" onClick={retryForm}>
            Try again
          </button>
        </div>
      )}
      <div
        className="ptk-body"
        data-contents={contentsShown ? (contentsOverlay ? "overlay" : "side") : undefined}
      >
        {outline && (
          <Contents
            id={contentsId}
            items={outline}
            open={contentsShown}
            overlay={contentsOverlay}
            expanded={expandedEntries}
            onToggle={toggleEntry}
            onChoose={openEntry}
            onClose={closeContents}
          />
        )}
        <div
          className={gesturePreview?.active ? "ptk-scroll ptk-scroll-pinching" : "ptk-scroll"}
          ref={scrollRef}
          onClick={focusPages}
          onKeyDown={handleKeyDown}
          onScroll={(event) => recordScroll(event.currentTarget)}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerEnd}
          onPointerCancel={handlePointerEnd}
          style={{ overflowAnchor: "none" }}
          // Focusable so the pages can be scrolled with the arrow keys.
          tabIndex={0}
          role="region"
          aria-label={regionLabel}
        >
          {content}
        </div>
      </div>
      {dimmed && <DimFilter id={filterId} />}
      {fillableForm && <fillableForm.Footer />}
      <div className="ptk-visually-hidden" role="status">
        {announcement.text}
        {/* Alternating this makes a repeat of the same words a change. */}
        {announcement.count % 2 ? "\u00a0" : ""}
      </div>
    </div>
  );
}
