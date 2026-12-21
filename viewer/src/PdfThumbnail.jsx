import React, { useCallback, useEffect, useRef, useState } from "react";

import PdfPage from "./PdfPage.jsx";
import useDocument, { isMissingWorkerError, MISSING_WORKER_MESSAGE } from "./useDocument.js";
import useInView from "./useInView.js";

// A small picture of one page, e.g. for a list of notices. The PDF is only
// fetched once the thumbnail scrolls near the screen.
export default function PdfThumbnail({
  url,
  thumbnailUrl,
  page = 1,
  width = 120,
  className,
  label,
  decorative = false,
}) {
  const ref = useRef(null);
  const inView = useInView(ref);
  const [failedThumbnailUrl, setFailedThumbnailUrl] = useState(null);

  const showThumbnail = page === 1 && Boolean(thumbnailUrl) && failedThumbnailUrl !== thumbnailUrl;
  const [thumbnailSize, setThumbnailSize] = useState(null);
  const { pdf, error } = useDocument(inView && !showThumbnail ? url : null);
  const number = pdf ? Math.min(page, pdf.numPages) : page;
  const [loaded, setLoaded] = useState({ pdf: null, number: null, size: null, error: false });
  const [drawState, setDrawState] = useState({
    pdf: null,
    number: null,
    drawn: false,
    error: false,
  });

  useEffect(() => {
    if (!pdf) return undefined;

    let cancelled = false;
    pdf.getPage(number).then(
      (p) => {
        if (!cancelled) {
          setLoaded({ pdf, number, size: p.getViewport({ scale: 1 }), error: false });
        }
      },
      () => {
        if (!cancelled) setLoaded({ pdf, number, size: null, error: true });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pdf, number]);

  const pageMatches = Boolean(pdf && loaded.pdf === pdf && loaded.number === number);
  const size = pageMatches ? loaded.size : null;
  const pageError = pageMatches && loaded.error;

  const drawMatches = Boolean(pdf && drawState.pdf === pdf && drawState.number === number);
  const drawn = drawMatches && drawState.drawn;
  const drawError = drawMatches && drawState.error;

  const failed = Boolean(error || pageError || drawError);
  const serverThumbnailActive = inView && showThumbnail;

  const handleDrawn = useCallback(() => {
    setDrawState({ pdf, number, drawn: true, error: false });
  }, [pdf, number]);

  const handleDrawError = useCallback(() => {
    setDrawState({ pdf, number, drawn: false, error: true });
  }, [pdf, number]);

  const scale = size ? width / size.width : null;
  // A4 proportions until the real size is known.
  const serverSize = thumbnailSize?.url === thumbnailUrl ? thumbnailSize : null;
  const height =
    showThumbnail && serverSize
      ? Math.round((width * serverSize.height) / serverSize.width)
      : size
        ? Math.floor(size.height * scale)
        : Math.round(width * Math.SQRT2);

  return (
    <div
      ref={ref}
      className={className ? `ptk-thumbnail ${className}` : "ptk-thumbnail"}
      style={{ width, height }}
      aria-hidden={decorative || undefined}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : (label ?? `Page ${number}`)}
    >
      {serverThumbnailActive && (
        <img
          className="ptk-thumbnail-image"
          src={thumbnailUrl}
          alt=""
          onLoad={(event) => {
            const { naturalWidth, naturalHeight } = event.currentTarget;
            if (naturalWidth && naturalHeight) {
              setThumbnailSize({ url: thumbnailUrl, width: naturalWidth, height: naturalHeight });
            }
          }}
          onError={() => setFailedThumbnailUrl(thumbnailUrl)}
        />
      )}
      {size && !failed && !showThumbnail && (
        <PdfPage
          pdf={pdf}
          number={number}
          width={width}
          height={height}
          scale={scale}
          visible
          decorative
          onDrawn={handleDrawn}
          onError={handleDrawError}
        />
      )}
      {!serverThumbnailActive && !drawn && !failed && (
        <span className="ptk-thumbnail-placeholder" aria-hidden="true" />
      )}
      {!serverThumbnailActive && failed && (
        <span
          className="ptk-thumbnail-error"
          aria-hidden="true"
          title={isMissingWorkerError(error) ? MISSING_WORKER_MESSAGE : undefined}
        >
          {isMissingWorkerError(error) ? "No worker" : "PDF"}
        </span>
      )}
    </div>
  );
}
