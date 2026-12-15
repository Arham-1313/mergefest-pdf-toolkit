import React, { useEffect, useState } from "react";

import { PdfThumbnail, PdfViewer } from "../src/index.js";
import { loadNotices, searchNotices } from "./notices.js";

function formatDate(value) {
  return new Date(value).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export default function App() {
  const [notices, setNotices] = useState(null);
  const [searchable, setSearchable] = useState(false);
  const [open, setOpen] = useState(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState(null);
  const [searchError, setSearchError] = useState(null);

  useEffect(() => {
    loadNotices().then((loaded) => {
      setNotices(loaded.notices);
      setSearchable(loaded.searchable);
      if (loaded.notices.length > 0) {
        setOpen({ notice: loaded.notices[0], page: 1 });
      }
    });
  }, []);

  async function handleSearch(event) {
    event.preventDefault();
    if (!query.trim()) {
      setResults(null);
      return;
    }
    try {
      setResults(await searchNotices(query));
      setSearchError(null);
    } catch (error) {
      setSearchError(error.message);
    }
  }

  function clearSearch() {
    setQuery("");
    setResults(null);
    setSearchError(null);
  }

  return (
    <div className="demo">
      <aside className="demo-sidebar">
        <h1>Notices</h1>

        {searchable ? (
          <form className="demo-search" onSubmit={handleSearch}>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search inside notices"
              aria-label="Search inside notices"
            />
            <button type="submit">Search</button>
          </form>
        ) : (
          notices && (
            <p className="demo-note">
              Showing the sample notices. Start the backend to search them (see CONTRIBUTING.md).
            </p>
          )
        )}
        {searchError && <p className="demo-error">{searchError}</p>}

        {results ? (
          <>
            <button type="button" className="demo-link" onClick={clearSearch}>
              ← All notices
            </button>
            <p className="demo-note">
              {results.length === 0
                ? `Nothing found for "${query}".`
                : `${results.length} page${results.length === 1 ? "" : "s"} found`}
            </p>
            <ul className="demo-list">
              {results.map((result) => (
                <li key={`${result.document.id}-${result.page}`}>
                  <button
                    type="button"
                    className="demo-result"
                    onClick={() => setOpen({ notice: result.document, page: result.page })}
                  >
                    <strong>{result.document.title}</strong>
                    <span className="demo-meta">Page {result.page}</span>
                    <span className="demo-snippet">{result.snippet}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <ul className="demo-list">
            {notices === null && <li className="demo-note">Loading…</li>}
            {notices &&
              notices.map((notice) => (
                <li key={notice.id}>
                  <button
                    type="button"
                    className={
                      open && open.notice.id === notice.id ? "demo-notice selected" : "demo-notice"
                    }
                    onClick={() => setOpen({ notice, page: 1 })}
                  >
                    <PdfThumbnail url={notice.fileUrl} width={56} />
                    <span>
                      <strong>{notice.title}</strong>
                      <span className="demo-meta">
                        {formatDate(notice.uploadedAt)} · {notice.pageCount} page
                        {notice.pageCount === 1 ? "" : "s"}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
          </ul>
        )}
      </aside>

      <main className="demo-main">
        {open ? (
          <PdfViewer
            key={`${open.notice.id}-${open.page}`}
            url={open.notice.fileUrl}
            title={open.notice.title}
            fileName={open.notice.title}
            initialPage={open.page}
          />
        ) : (
          <p className="demo-empty">{notices ? "No notices yet." : ""}</p>
        )}
      </main>
    </div>
  );
}
