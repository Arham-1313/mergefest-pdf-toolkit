export function fileNameFromUrl(url) {
  try {
    const last = new URL(url, "http://localhost/").pathname.split("/").pop();
    const decoded = decodeURIComponent(last);
    if (decoded) return decoded.toLowerCase().endsWith(".pdf") ? decoded : `${decoded}.pdf`;
  } catch {
    // Fall back to the default below.
  }
  return "form.pdf";
}

// Saves bytes as a file through a blob URL that is revoked straight away.
export function downloadBytes(bytes, fileName) {
  const href = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  try {
    const link = document.createElement("a");
    link.href = href;
    link.download = fileName;
    link.rel = "noopener";
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    URL.revokeObjectURL(href);
  }
}
