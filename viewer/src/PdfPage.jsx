import React, { memo, useCallback, useEffect, useRef, useState } from "react";

import DimFilter from "./DimFilter.jsx";
import { cappedPixelRatio } from "./layout.js";
import { renderTextLayer } from "./pdfjs.js";
import { pagePictures } from "./pictures.js";
import { applyReadingOrder, applyTaggedOrder, readingOrder, taggedStructure } from "./structure.js";
import { safeLinkUrl, linkPosition, resolveDestination } from "./links.js";

function releaseCanvas(canvas) {
  if (!canvas) return;
  canvas.width = 0;
  canvas.height = 0;
}

// PDF.js's cancel() finishes off a drawing even when it's already done, so a
// render that has finished is never cancelled.
function render(page, options) {
  const task = page.render(options);
  let settled = false;
  const settle = () => {
    settled = true;
  };
  task.promise.then(settle, settle);
  return {
    promise: task.promise,
    cancel() {
      if (!settled) task.cancel();
    },
  };
}

// The sharp slice drawn when zoomed in is a canvas of its own, so it gets the
// pictures in fractions of the slice instead of the page.
function picturesInTile(pictures, tile, width, height) {
  return pictures
    .map((p) => ({
      ...p,
      left: (p.left * width - tile.left) / tile.width,
      top: (p.top * height - tile.top) / tile.height,
      width: (p.width * width) / tile.width,
      height: (p.height * height) / tile.height,
    }))
    .filter((p) => p.left < 1 && p.top < 1 && p.left + p.width > 0 && p.top + p.height > 0);
}

function PdfPage({
  pdf,
  number,
  pageCount,
  width,
  height,
  scale,
  // The scale width and height are laid out at. While a pinch or Ctrl+wheel
  // zoom is previewed, the pages are stretched with a CSS transform and
  // `scale` is already the one being previewed (see PdfViewer).
  layoutScale = scale,
  visible,
  // The text layer is kept for more pages than the canvas (see PdfViewer), so
  // a screen reader can read on past the pages on screen.
  textVisible = visible,
  // Pages without text get "button" (next to the loaded ones) or "plain".
  placeholder = null,
  onGoToPage,
  onGoToDestination,
  onFocusPage,
  tile,
  highlights,
  style,
  onDrawn,
  onError,
  decorative = false,
  // "Dim pages": viewer.css dims the canvas with the viewer's filter. A page
  // with photos, logos or highlights (pictures.js) gets a filter of its own,
  // `${filterId}-page-N`, that leaves them as they are. Nothing is drawn
  // again: the canvas and the PDF stay as they are.
  dimmed = false,
  filterId = "ptk-dim-pages",
  // With a fillable viewer: the form, which shows the page's fields and the
  // text and ticks added to it (see forms/PageLayer.jsx).
  form,
}) {
  const pageRef = useRef(null);
  const buttonFocused = useRef(false);
  const canvasRef = useRef(null);
  const tileCanvasRef = useRef(null);
  const textLayerRef = useRef(null);
  const drawnAt = useRef(null);
  const tileDrawnAt = useRef(null);
  const textBuiltAt = useRef(null);
  const [failed, setFailed] = useState(false);
  // PDF.js knows where the page's images are once it has been drawn: the
  // document this page was last drawn from.
  const [drawnFrom, setDrawnFrom] = useState(null);
  // The parts of the page left undimmed (null until known), and their document.
  const [found, setFound] = useState(null);
  const pictures = found && found.pdf === pdf ? found.pictures : null;
  // Whether the page has any text: null until its text layer has been built.
  const [hasText, setHasText] = useState(null);
  const [linkData, setLinkData] = useState(null);

  const links =
    textVisible && !decorative && linkData?.pdf === pdf && linkData?.number === number
      ? linkData.links
      : [];
  // With a fillable form: the check box and radio button drawings the page
  // canvas hands to the form's fields, and how to tell the fields to take them.
  const [fieldCanvases] = useState(() => new Map());
  const refreshFields = useRef(null);
  const setRefreshFields = useCallback((refresh) => {
    refreshFields.current = refresh;
  }, []);
  // The form asks for the page to be drawn again when it makes new fields
  // (after Clear), so they get their own check box drawings.
  const [redraws, setRedraws] = useState(0);
  const redrawFields = useCallback(() => {
    drawnAt.current = null;
    setRedraws((count) => count + 1);
  }, []);

  const ratio = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
  const baseRatio = cappedPixelRatio(width, height, ratio);
  const overCap = baseRatio < ratio;

  useEffect(() => {
    if (!visible) {
      releaseCanvas(canvasRef.current);
      drawnAt.current = null;
      fieldCanvases.clear();
      return undefined;
    }

    const drawKey = `${scale}:${baseRatio}`;
    if (drawnAt.current === drawKey) return undefined;

    let cancelled = false;
    let task = null;
    pdf
      .getPage(number)
      .then((page) => {
        if (cancelled) return undefined;
        // Draw at the screen's real pixel density (capped so mobile browsers
        // don't drop huge canvases). CSS then scales it to width x height.
        const viewport = page.getViewport({ scale: scale * baseRatio });
        const canvas = canvasRef.current;
        // Resizing clears the canvas, so invalidate drawnAt immediately in
        // case this render is cancelled before it finishes (e.g. zoom back).
        drawnAt.current = null;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        // PDF.js notes where images go, the first time only, for "Dim pages".
        task = render(page, {
          canvas,
          viewport,
          ...(form ? form.drawOptions(fieldCanvases) : {}),
          ...(!decorative ? { recordImages: true } : {}),
        });
        return task.promise.then(() => {
          drawnAt.current = drawKey;
          refreshFields.current?.();
          if (!cancelled) {
            if (!decorative) setDrawnFrom(pdf);
            onDrawn?.();
          }
        });
      })
      .catch((error) => {
        if (!cancelled && error.name !== "RenderingCancelledException") {
          setFailed(true);
          onError?.();
        }
      });

    return () => {
      cancelled = true;
      if (task) task.cancel();
    };
  }, [
    pdf,
    number,
    scale,
    visible,
    baseRatio,
    decorative,
    onDrawn,
    onError,
    form,
    fieldCanvases,
    redraws,
  ]);

  useEffect(() => {
    const tileCanvas = tileCanvasRef.current;
    if (!visible || !overCap || !tile) {
      releaseCanvas(tileCanvas);
      tileDrawnAt.current = null;
      return undefined;
    }

    const tileRatio = cappedPixelRatio(tile.width, tile.height, ratio);
    const tileKey = `${scale}:${tile.left}:${tile.top}:${tile.width}:${tile.height}:${tileRatio}`;
    if (tileDrawnAt.current === tileKey) return undefined;

    let cancelled = false;
    let task = null;
    // Hide the stale overlay while redrawing so the base canvas shows cleanly
    // underneath, and invalidate tileDrawnAt so scrolling back redraws it.
    tileDrawnAt.current = null;
    if (tileCanvas) tileCanvas.style.visibility = "hidden";

    pdf
      .getPage(number)
      .then((page) => {
        if (cancelled || !tileCanvasRef.current) return undefined;
        const canvas = tileCanvasRef.current;
        const viewport = page.getViewport({ scale: scale * tileRatio });
        canvas.width = Math.floor(tile.width * tileRatio);
        canvas.height = Math.floor(tile.height * tileRatio);
        const transform = [1, 0, 0, 1, -tile.left * tileRatio || 0, -tile.top * tileRatio || 0];
        // The tile's own check box drawings are thrown away: the fields
        // show the ones from the page canvas.
        task = render(page, {
          canvas,
          viewport,
          transform,
          ...(form ? form.drawOptions(new Map()) : {}),
        });
        return task.promise.then(() => {
          tileDrawnAt.current = tileKey;
          if (!cancelled) canvas.style.visibility = "visible";
        });
      })
      .catch((error) => {
        if (!cancelled && error.name !== "RenderingCancelledException") {
          setFailed(true);
        }
      });

    return () => {
      cancelled = true;
      if (task) task.cancel();
    };
  }, [pdf, number, scale, visible, overCap, ratio, tile, form]);
  function handlePageClick(event) {
    if (event.defaultPrevented || event.button !== 0) return;

    if (event.target.closest("a, button, input, textarea, select, [contenteditable]")) {
      return;
    }

    const selection = window.getSelection();

    if (selection && !selection.isCollapsed) return;

    const anchors = pageRef.current.querySelectorAll(".ptk-pdf-link");

    for (const anchor of anchors) {
      const rect = anchor.getBoundingClientRect();

      if (
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom
      ) {
        anchor.click();
        return;
      }
    }
  }
  function handlePageMouseMove(event) {
    const anchors = pageRef.current.querySelectorAll(".ptk-pdf-link");

    const overLink = Array.from(anchors).some((anchor) => {
      const rect = anchor.getBoundingClientRect();

      return (
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom
      );
    });

    pageRef.current.classList.toggle("ptk-over-link", overLink);
  }
  // Once the page is drawn and dimmed, find its photos, logos and highlights.
  const wantPictures = dimmed && !decorative && drawnFrom === pdf && pictures === null;
  useEffect(() => {
    if (!wantPictures) return undefined;
    let cancelled = false;
    pdf
      .getPage(number)
      .then(async (page) => {
        const annotations = page.getAnnotations
          ? await page.getAnnotations({ intent: "display" }).catch(() => [])
          : [];
        if (cancelled) return;
        setFound({
          pdf,
          pictures: pagePictures({
            imageCoordinates: page.imageCoordinates,
            annotations,
            viewport: page.getViewport({ scale: 1 }),
          }),
        });
      })
      .catch(() => {
        // Without them, the whole page is dimmed.
        if (!cancelled) setFound({ pdf, pictures: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [wantPictures, pdf, number]);

  useEffect(() => {
    if (decorative) return undefined;
    if (!textVisible) {
      if (textLayerRef.current) textLayerRef.current.replaceChildren();
      textBuiltAt.current = null;
      return undefined;
    }
    if (textBuiltAt.current === scale) return undefined;

    let cancelled = false;
    let task = null;
    pdf
      .getPage(number)
      .then(async (page) => {
        // A tagged PDF says what its headings, lists and tables are.
        const tree = page.getStructTree ? await page.getStructTree().catch(() => null) : null;
        const tagged = tree ? taggedStructure(tree) : null;
        const textContent = await page.getTextContent({ includeMarkedContent: Boolean(tagged) });
        const container = textLayerRef.current;
        if (cancelled || !container) return;
        container.replaceChildren();
        container.style.setProperty("--total-scale-factor", String(scale));
        const viewport = page.getViewport({ scale });
        task = renderTextLayer({ textContentSource: textContent, container, viewport });
        await task.promise;
        if (cancelled) return;
        if (tagged) {
          applyTaggedOrder(container, tagged);
        } else {
          applyReadingOrder(container, readingOrder(textContent.items), task.textDivs);
        }
        textBuiltAt.current = scale;
        setHasText(textContent.items.some((item) => item.str && item.str.trim() !== ""));
      })
      .catch((error) => {
        if (!cancelled && error.name !== "AbortException") {
          setFailed(true);
          onError?.();
        }
      });

    return () => {
      cancelled = true;
      if (task) task.cancel();
    };
  }, [pdf, number, scale, textVisible, decorative, onError]);

  // Focusing "Go to page" scrolls the page into view, which loads it and
  // removes the button. Keep the reader's place by moving focus to the page.
  useEffect(() => {
    if (textVisible && buttonFocused.current && pageRef.current) {
      buttonFocused.current = false;
      pageRef.current.focus({ preventScroll: true });
    }
  }, [textVisible]);
  useEffect(() => {
    if (decorative || !textVisible) return;

    let cancelled = false;

    async function loadLinks() {
      try {
        const page = await pdf.getPage(number);
        const annotations = await page.getAnnotations();
        const validLinks = annotations.filter(
          (annotation) =>
            annotation.subtype === "Link" && (safeLinkUrl(annotation.url) || annotation.dest),
        );

        const viewport = page.getViewport({
          scale: 1,
        });

        const resolvedLinks = await Promise.all(
          validLinks.map(async (link) => ({
            ...link,
            position: linkPosition(link.rect, viewport),
            destination: link.dest
              ? await resolveDestination(pdf, link.dest).catch(() => null)
              : null,
          })),
        );

        if (!cancelled) {
          setLinkData({
            pdf,
            number,
            links: resolvedLinks,
          });
        }
      } catch (error) {
        console.error("Link loading failed:", error);
        if (!cancelled) setLinkData(null);
      }
    }

    loadLinks();

    return () => {
      cancelled = true;
    };
  }, [pdf, number, decorative, textVisible]);

  if (decorative) {
    return (
      <div className="ptk-page" style={{ width, height, ...style }} data-page={number}>
        <canvas ref={canvasRef} style={{ width, height }} aria-hidden="true" />
        <div ref={textLayerRef} className="textLayer" />
        {failed && <span className="ptk-page-error">This page couldn&apos;t be shown.</span>}
      </div>
    );
  }

  // Only a page on screen with pictures needs a filter of its own.
  const ownFilter = dimmed && visible && pictures?.length > 0;
  const pageFilterId = `${filterId}-page-${number}`;
  const tilePictures =
    ownFilter && overCap && tile ? picturesInTile(pictures, tile, width, height) : [];
  // Without a filter of its own, a canvas gets the viewer's (see viewer.css).
  const filterStyle = (id, own) => (own ? { "--ptk-dim-filter": `url(#${id})` } : null);

  const total = pageCount ? ` of ${pageCount}` : "";
  const label = textVisible ? `Page ${number}${total}` : `Page ${number}${total}, not loaded`;
  // The canvas is only a picture of the text in the text layer. Screen readers
  // only hear about it when it's all there is: a scanned page.
  const canvasLabel =
    hasText === false
      ? { role: "img", "aria-label": `Page ${number}${total}: scanned image, no text to read` }
      : { "aria-hidden": "true" };

  return (
    <div
      ref={pageRef}
      className="ptk-page"
      style={{ width, height, ...style }}
      data-page={number}
      role="group"
      aria-label={label}
      tabIndex={-1}
      onClick={handlePageClick}
      onMouseMove={handlePageMouseMove}
      onMouseLeave={() => {
        pageRef.current.classList.remove("ptk-over-link");
      }}
      onFocus={(event) => {
        // Focus inside the page keeps its text loaded. Not for "Go to page"
        // itself: loading would remove the button before it could be clicked.
        if (onFocusPage && !event.target.classList.contains("ptk-goto")) onFocusPage(number);
      }}
    >
      <canvas
        ref={canvasRef}
        style={{ width, height, ...filterStyle(pageFilterId, ownFilter) }}
        {...canvasLabel}
      />
      {overCap && tile && (
        <canvas
          ref={tileCanvasRef}
          className="ptk-page-tile"
          aria-hidden="true"
          style={{
            position: "absolute",
            left: tile.left,
            top: tile.top,
            width: tile.width,
            height: tile.height,
            pointerEvents: "none",
            ...filterStyle(`${pageFilterId}-tile`, tilePictures.length > 0),
          }}
        />
      )}
      {ownFilter && <DimFilter id={pageFilterId} pictures={pictures} />}
      {tilePictures.length > 0 && <DimFilter id={`${pageFilterId}-tile`} pictures={tilePictures} />}
      <div ref={textLayerRef} className="textLayer" />

      <div className="ptk-link-layer">
        {links.map((link) => {
          const url = safeLinkUrl(link.url);
          const position = {
            left: link.position.left * layoutScale,
            top: link.position.top * layoutScale,
            width: link.position.width * layoutScale,
            height: link.position.height * layoutScale,
          };

          if (!url) {
            if (!link.destination || !onGoToDestination) return null;

            return (
              <a
                key={link.id}
                className="ptk-pdf-link"
                href="#"
                aria-label={`Go to page ${link.destination.pageNumber}`}
                style={position}
                draggable={false}
                onClick={(event) => {
                  event.preventDefault();
                  onGoToDestination(link.dest);
                }}
              />
            );
          }

          return (
            <a
              key={link.id}
              className="ptk-pdf-link"
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open ${url}`}
              style={position}
              draggable={false}
            />
          );
        })}
      </div>

      {!textVisible && placeholder === "button" && (
        <button
          type="button"
          className="ptk-button ptk-goto"
          onFocus={() => {
            buttonFocused.current = true;
          }}
          onBlur={() => {
            buttonFocused.current = false;
          }}
          onClick={() => onGoToPage?.(number)}
        >
          Go to page {number}
        </button>
      )}

      {highlights && highlights.length > 0 && (
        <div className="ptk-highlights" aria-hidden="true">
          {highlights.map((h) => (
            <span
              key={h.id}
              className={`ptk-highlight ptk-highlight-${h.type}`}
              data-active={h.active ? "true" : undefined}
              data-change-type={h.type}
              style={{
                left: h.x * scale,
                top: h.y * scale,
                width: h.width * scale,
                height: h.height * scale,
              }}
            />
          ))}
        </div>
      )}
      {/* After the text, so fields and added text are read and reached with
          Tab after the page's own words. Kept as long as the text is, so a
          screen reader reading on finds them too. */}
      {/* At the page's laid-out scale, so the transform that previews a pinch
          or Ctrl+wheel zoom stretches the fields and added items with the
          page, and they don't move on the page or get drawn again. */}
      {form && (
        <form.PageLayer
          pdf={pdf}
          number={number}
          scale={layoutScale}
          visible={textVisible}
          canvasMap={fieldCanvases}
          setRefresh={setRefreshFields}
          redraw={redrawFields}
        />
      )}
      {failed && <span className="ptk-page-error">This page couldn&apos;t be shown.</span>}
    </div>
  );
}

export default memo(PdfPage);
