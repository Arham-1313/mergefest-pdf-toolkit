import React, { memo, useEffect, useRef, useState } from "react";

import { cappedPixelRatio } from "./layout.js";
import { renderTextLayer } from "./pdfjs.js";

function releaseCanvas(canvas) {
  if (!canvas) return;
  canvas.width = 0;
  canvas.height = 0;
}

function PdfPage({
  pdf,
  number,
  width,
  height,
  scale,
  visible,
  tile,
  highlights,
  style,
  onDrawn,
  onError,
  decorative = false,
}) {
  const canvasRef = useRef(null);
  const tileCanvasRef = useRef(null);
  const textLayerRef = useRef(null);
  const drawnAt = useRef(null);
  const tileDrawnAt = useRef(null);
  const textBuiltAt = useRef(null);
  const [failed, setFailed] = useState(false);

  const ratio = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
  const baseRatio = cappedPixelRatio(width, height, ratio);
  const overCap = baseRatio < ratio;

  useEffect(() => {
    if (!visible) {
      releaseCanvas(canvasRef.current);
      drawnAt.current = null;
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
        task = page.render({ canvas, viewport });
        return task.promise.then(() => {
          drawnAt.current = drawKey;
          if (!cancelled) onDrawn?.();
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
  }, [pdf, number, scale, visible, baseRatio, onDrawn, onError]);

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
        task = page.render({ canvas, viewport, transform });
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
  }, [pdf, number, scale, visible, overCap, ratio, tile]);

  useEffect(() => {
    if (!visible || decorative || textBuiltAt.current === scale) return undefined;

    let cancelled = false;
    let task = null;
    pdf
      .getPage(number)
      .then((page) => {
        if (cancelled) return undefined;
        const container = textLayerRef.current;
        if (!container) return undefined;
        container.replaceChildren();
        container.style.setProperty("--total-scale-factor", String(scale));
        const viewport = page.getViewport({ scale });
        const textContentSource = page.streamTextContent();
        task = renderTextLayer({ textContentSource, container, viewport });
        return task.promise.then(() => {
          textBuiltAt.current = scale;
        });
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
  }, [pdf, number, scale, visible, decorative, onError]);

  return (
    <div className="ptk-page" style={{ width, height, ...style }} data-page={number}>
      <canvas
        ref={canvasRef}
        style={{ width, height }}
        role={decorative ? undefined : "img"}
        aria-label={decorative ? undefined : `Page ${number}`}
        aria-hidden={decorative || undefined}
      />
      {overCap && tile && (
        <canvas
          ref={tileCanvasRef}
          className="ptk-page-tile"
          style={{
            position: "absolute",
            left: tile.left,
            top: tile.top,
            width: tile.width,
            height: tile.height,
            pointerEvents: "none",
          }}
        />
      )}
      <div ref={textLayerRef} className="textLayer" />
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
      {failed && <span className="ptk-page-error">This page couldn&apos;t be shown.</span>}
    </div>
  );
}

export default memo(PdfPage);
