import { useEffect, useState } from "react";

// The size of every page at scale 1, needed to lay out the whole document
// before any page is drawn. Lays out from page 1's size straight away, then
// switches to the real sizes once every page has been read.
export default function usePageSizes(pdf) {
  const [loaded, setLoaded] = useState({ pdf: null, sizes: null });

  useEffect(() => {
    if (!pdf) return undefined;

    let cancelled = false;

    async function fetchSizes() {
      const firstPage = await pdf.getPage(1);
      if (cancelled) return;

      const firstViewport = firstPage.getViewport({ scale: 1 });
      const initialSize = { width: firstViewport.width, height: firstViewport.height };
      setLoaded({ pdf, sizes: Array(pdf.numPages).fill(initialSize) });

      if (pdf.numPages <= 1) return;

      const numbers = Array.from({ length: pdf.numPages - 1 }, (_, i) => i + 2);
      const pages = await Promise.all(numbers.map((n) => pdf.getPage(n)));
      if (cancelled) return;

      const sizes = [initialSize];
      for (const page of pages) {
        const { width, height } = page.getViewport({ scale: 1 });
        sizes.push({ width, height });
      }

      setLoaded({ pdf, sizes });
    }

    fetchSizes();

    return () => {
      cancelled = true;
    };
  }, [pdf]);

  return pdf && loaded.pdf === pdf ? loaded.sizes : null;
}
