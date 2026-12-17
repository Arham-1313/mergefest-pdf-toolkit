# Changelog

## 0.1.0 (unreleased)

- Django app `pdf_toolkit`: stores PDFs, pulls out each page's text with pypdf, and has a JSON API to list documents, serve their files and search their text. Documents can be added in the Django admin or with `manage.py add_pdfs`.
- React components `PdfViewer` (page buttons, zoom, download; only draws pages near the screen) and `PdfThumbnail`.
- A demo app and five made-up notices to try them with.
- Search finds phrases that run onto the next line, and words hyphenated across a line break (a search for "examination" finds "examina-" + "tion", and "make-up" still finds "make-" + "up"). The stored page text is unchanged, so existing documents don't need `manage.py reindex`.
- Apps can make the PDFs on their own models searchable where they are, with `pdf_toolkit.registry.register()`, instead of copying them into `Document`s. Search returns them next to documents, newest first, each pointing back to the app's object. `manage.py reindex --model app.model` re-indexes a registered model. **Migration:** `0002_indexed_file` adds the `IndexedFile` model and lets a `Page` belong to either a `Document` or an `IndexedFile`. It only adds a table, nullable columns and constraints, so existing documents and their pages are kept as they are and don't need re-indexing. `Document` and the API work as before.
