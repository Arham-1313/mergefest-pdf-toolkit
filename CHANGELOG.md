# Changelog

## 0.1.0 (unreleased)

- Django app `pdf_toolkit`: stores PDFs, pulls out each page's text with pypdf, and has a JSON API to list documents, serve their files and search their text. Documents can be added in the Django admin or with `manage.py add_pdfs`.
- React components `PdfViewer` (page buttons, zoom, download; only draws pages near the screen) and `PdfThumbnail`.
- A demo app and seven made-up notices to try them with, including a tagged one and a two-column one.
- Search finds phrases that run onto the next line, and words hyphenated across a line break (a search for "examination" finds "examina-" + "tion", and "make-up" still finds "make-" + "up"). The stored page text is unchanged, so existing documents don't need `manage.py reindex`.
- `PdfViewer` works with a screen reader and the keyboard. Each page is a named group whose text is read in order, with headings, lists and tables (from the structure tree of tagged PDFs, and worked out from the layout for the rest). The title and page count are announced when a notice opens, page changes from Previous and Next and zoom changes are announced, and the toolbar keeps focus at the first and last page and the zoom limits. Text is loaded for three pages either side of the ones on screen. Toolbar buttons that can't be used now have `aria-disabled` instead of `disabled`, and the page canvas is hidden from screen readers unless the page is a scanned image.
