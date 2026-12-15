import { useEffect, useState } from "react";

function cleanTitle(value) {
  if (typeof value !== "string") return null;
  const cleaned = value.replace(/\s+/g, " ").trim();
  return cleaned || null;
}

// The title stored in the PDF: the XMP dc:title if there is a usable one,
// otherwise the Title in the document info. Like PDF.js's own viewer, skip
// "Untitled" and dc:titles with invalid characters, which some PDF
// producers write.
function titleFromMetadata({ info, metadata } = {}) {
  const xmpTitle = cleanTitle(metadata ? metadata.get("dc:title") : null);
  if (xmpTitle && xmpTitle !== "Untitled" && !/[￰-￿]/.test(xmpTitle)) {
    return xmpTitle;
  }
  return cleanTitle(info ? info.Title : null);
}

/**
 * The title to show for the document: `title` itself if it's a string, the
 * title stored in the PDF if it's `true`, or null when there's nothing to
 * show.
 */
export default function useDocumentTitle(pdf, title) {
  const [stored, setStored] = useState({ pdf: null, title: null });
  const wantStored = title === true;

  useEffect(() => {
    if (!wantStored || !pdf) return undefined;

    let cancelled = false;
    pdf.getMetadata().then(
      (data) => {
        if (!cancelled) setStored({ pdf, title: titleFromMetadata(data) });
      },
      () => {
        if (!cancelled) setStored({ pdf, title: null });
      },
    );

    return () => {
      cancelled = true;
    };
  }, [pdf, wantStored]);

  if (wantStored) {
    // Only use a title read from this document, never the previous one's.
    return stored.pdf === pdf ? stored.title : null;
  }
  return cleanTitle(title);
}
