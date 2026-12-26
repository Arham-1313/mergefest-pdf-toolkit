import React, { useEffect, useRef, useState } from "react";

import { PdfCompare, PdfThumbnail, PdfViewer } from "../src/index.js";
import { MAX_ZOOM, MIN_ZOOM, clampZoom } from "../src/layout.js";
import { loadNotices, noticeHash, readNoticeHash, searchNotices } from "./notices.js";
import { highlight } from "./highlight.jsx";
const ZOOM_STORAGE_KEY = "pdf-toolkit-zoom";

function readSavedZoom() {
  try {
    const raw = window.localStorage.getItem(ZOOM_STORAGE_KEY);
    if (!raw || raw === "fit-width") return "fit-width";
    const parsed = Number(raw);
    if (Number.isFinite(parsed) && parsed > 0) {
      return clampZoom(parsed);
    }
    return "fit-width";
  } catch {
    return "fit-width";
  }
}

function saveZoomPreference(value) {
  try {
    if (value === "fit-width") {
      window.localStorage.setItem(ZOOM_STORAGE_KEY, "fit-width");
      return;
    }
    if (typeof value === "number" && Number.isFinite(value) && value > 0) {
      window.localStorage.setItem(ZOOM_STORAGE_KEY, String(clampZoom(value)));
    }
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

import { NoticeTables, PageLink, RowCard } from "./Tables.jsx";
import { VersionBanner, olderVersions } from "./Versions.jsx";

function count(number, thing) {
  return `${number} ${thing}${number === 1 ? "" : "s"}`;
}

// "1 table row and 2 pages found", leaving out what wasn't found.
function foundMessage({ pages, tableRows }, query) {
  const found = [];
  if (tableRows.length > 0) found.push(count(tableRows.length, "table row"));
  if (pages.length > 0) found.push(count(pages.length, "page"));
  return found.length > 0 ? `${found.join(" and ")} found` : `Nothing found for "${query}".`;
}

// "and 27 more pages", for the last result of a notice that has other matching pages.
function morePages(pages, index) {
  const { document, matchingPages } = pages[index];
  const isSame = (other) => other.document.id === document.id;
  if (pages.slice(index + 1).some(isSame)) return "";
  const more = matchingPages - pages.filter(isSame).length;
  return more > 0 ? ` · and ${count(more, "more page")}` : "";
}

function formatDate(value) {
  return new Date(value).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

// Must match the breakpoint in demo.css.
function isNarrow() {
  return window.matchMedia?.("(max-width: 767px)").matches ?? false;
}

function hasNoticeHash() {
  return new URLSearchParams(window.location.hash.slice(1)).has("notice");
}

export default function App() {
  const [notices, setNotices] = useState(null);
  const [comparePairs, setComparePairs] = useState([]);
  const [searchable, setSearchable] = useState(false);
  const [open, setOpen] = useState(null);
  const [compare, setCompare] = useState(null);
  const [pickOld, setPickOld] = useState("");
  const [pickNew, setPickNew] = useState("");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState(null);
  const [searchError, setSearchError] = useState(null);
  const activeHash = useRef(null);
  const navigation = useRef(0);
  const [searchedQuery, setSearchedQuery] = useState("");
  const [dates, setDates] = useState({ from: "", to: "" });
  // Only the answer to the latest search is shown.
  const latestSearch = useRef(0);
  // Only matters on narrow screens, where the list and the viewer take turns.
  const [viewing, setViewing] = useState(hasNoticeHash);

  useEffect(() => {
    loadNotices().then((loaded) => {
      setNotices(loaded.notices);
      setSearchable(loaded.searchable);
    });
    fetch("/compare/manifest.json")
      .then((res) => (res.ok ? res.json() : []))
      .then((pairs) => setComparePairs(pairs))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!notices) return;
    let pending;

    async function restoreNotice() {
      pending?.abort();
      const { signal } = (pending = new AbortController());
      const hash = window.location.hash;
      const previousNavigation = navigation.current;
      const linked = hasNoticeHash();
      // A phone starts on the list, so don't put the default notice in the URL.
      const showList = !linked && isNarrow();
      if (showList) {
        setViewing(false);
        if (navigation.current) return;
      }
      const selection = await readNoticeHash(hash, notices, searchable, signal);
      if (
        signal.aborted ||
        hash !== window.location.hash ||
        previousNavigation !== navigation.current
      )
        return;

      if (selection && !showList) {
        const nextHash = noticeHash(selection.notice, selection.page);
        if (nextHash !== hash) window.history.replaceState(window.history.state, "", nextHash);
        activeHash.current = nextHash;
      }
      setOpen(selection && { ...selection, navigation: ++navigation.current });
      setViewing(linked);
    }

    restoreNotice();
    window.addEventListener("hashchange", restoreNotice);
    return () => {
      pending?.abort();
      window.removeEventListener("hashchange", restoreNotice);
    };
  }, [notices, searchable]);

  function openNotice(notice, page) {
    const hash = noticeHash(notice, page);
    setViewing(true);
    if (hash === window.location.hash && hash === activeHash.current) return;
    if (hash !== window.location.hash) window.history.pushState({ fromList: true }, "", hash);
    activeHash.current = hash;
    setOpen({ notice, page, navigation: ++navigation.current });
  }

  function rememberPage(selection, page) {
    if (selection.navigation !== navigation.current || window.location.hash !== activeHash.current)
      return;
    const hash = noticeHash(selection.notice, page);
    if (hash === activeHash.current) return;
    // Keep the current link shareable without adding a Back entry per page scrolled.
    window.history.replaceState(window.history.state, "", hash);
    activeHash.current = hash;
  }

  const [savedZoom, setSavedZoom] = useState(() => readSavedZoom());

  function handleZoomChange(scale) {
    const clamped =
      typeof scale === "number" && Number.isFinite(scale) && scale > 0
        ? Math.min(Math.max(scale, MIN_ZOOM), MAX_ZOOM)
        : "fit-width";
    setSavedZoom(clamped);
    saveZoomPreference(clamped);
  }

  function backToList() {
    if (compare) {
      setCompare(null);
      setViewing(false);
      return;
    }
    if (window.history.state?.fromList) {
      window.history.back();
      return;
    }
    // Opened from a shared link, so there is no list entry to go back to.
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    activeHash.current = null;
    setViewing(false);
  }

  async function runSearch(range) {
    const id = ++latestSearch.current;
    if (!query.trim()) {
      setResults(null);
      setSearchError(null);
      return;
    }
    try {
      const found = await searchNotices(query, range);
      if (id !== latestSearch.current) return;
      setResults(found);
      setSearchedQuery(query);
      setSearchError(null);
    } catch (error) {
      if (id !== latestSearch.current) return;
      setResults(null);
      setSearchError(error.message);
    }
  }

  function handleSearch(event) {
    event.preventDefault();
    runSearch(dates);
  }

  function changeDate(name, value) {
    const range = { ...dates, [name]: value };
    setDates(range);
    runSearch(range);
  }

  function clearSearch() {
    latestSearch.current += 1;
    setQuery("");
    setDates({ from: "", to: "" });
    setResults(null);
    setSearchError(null);
    setSearchedQuery("");
  }

  return (
    <div className={viewing ? "demo viewing" : "demo"}>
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
            <div className="demo-dates">
              {["from", "to"].map((name) => (
                <label key={name}>
                  {name === "from" ? "From" : "To"}
                  <input
                    type="date"
                    value={dates[name]}
                    onChange={(event) => changeDate(name, event.target.value)}
                  />
                </label>
              ))}
            </div>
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
            <p className="demo-note">{foundMessage(results, query)}</p>
            {results.replacedMatches > 0 && (
              <p className="demo-note">
                {count(results.replacedMatches, "result")} in{" "}
                {results.replacedMatches === 1 ? "a notice" : "notices"} that{" "}
                {results.replacedMatches === 1 ? "has" : "have"} been replaced.{" "}
                <button
                  type="button"
                  className="demo-link"
                  onClick={() => runSearch({ ...dates, all: true })}
                >
                  Show replaced notices
                </button>
              </p>
            )}
            {results.tableRows.map((row, index) => (
              <RowCard key={index} columns={row.columns} cells={row.cells} query={searchedQuery}>
                <span className="demo-meta">{row.document.title}</span>
                <PageLink page={row.page} onOpen={(page) => openNotice(row.document, page)} />
              </RowCard>
            ))}
            <ul className="demo-list">
              {results.pages.map((result, index) => (
                <li key={`${result.document.id}-${result.page}`}>
                  <button
                    type="button"
                    className="demo-result"
                    onClick={() => openNotice(result.document, result.page)}
                  >
                    <strong>{result.document.title}</strong>
                    <span className="demo-meta">
                      Page {result.page}
                      {result.olderVersions > 0 && ` · ${olderVersions(result.olderVersions)}`}
                      {morePages(results.pages, index)}
                    </span>
                    {result.replaced && (
                      <span className="demo-replaced-tag">Replaced by a newer version</span>
                    )}
                    <span className="demo-snippet">{highlight(result.snippet, searchedQuery)}</span>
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
                    onClick={() => {
                      setCompare(null);
                      openNotice(notice, 1);
                    }}
                  >
                    <PdfThumbnail
                      url={notice.fileUrl}
                      thumbnailUrl={notice.thumbnailUrl}
                      width={56}
                      decorative
                    />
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

        {comparePairs.length > 0 && (
          <>
            <h2 style={{ fontSize: 15, margin: "18px 0 8px" }}>Compare versions</h2>
            <ul className="demo-list">
              {comparePairs.map((pair) => (
                <li key={pair.id}>
                  <button
                    type="button"
                    className={
                      compare && compare.id === pair.id ? "demo-notice selected" : "demo-notice"
                    }
                    onClick={() => {
                      setCompare(pair);
                      setViewing(true);
                    }}
                  >
                    <span>
                      <strong>{pair.label}</strong>
                      <span className="demo-meta">
                        {pair.expectedChanges} expected change
                        {pair.expectedChanges === 1 ? "" : "s"}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}

        {notices && notices.length >= 2 && (
          <div style={{ marginTop: 16 }}>
            <h2 style={{ fontSize: 15, margin: "0 0 8px" }}>Compare any two</h2>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <select
                aria-label="Old notice"
                value={pickOld}
                onChange={(e) => setPickOld(e.target.value)}
              >
                <option value="">Select old notice…</option>
                {notices.map((n) => (
                  <option key={n.id} value={n.fileUrl}>
                    {n.title}
                  </option>
                ))}
              </select>
              <select
                aria-label="New notice"
                value={pickNew}
                onChange={(e) => setPickNew(e.target.value)}
              >
                <option value="">Select new notice…</option>
                {notices.map((n) => (
                  <option key={n.id} value={n.fileUrl}>
                    {n.title}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!pickOld || !pickNew}
                onClick={() => {
                  setCompare({
                    id: `custom-${pickOld}-${pickNew}`,
                    label: "Custom comparison",
                    oldFile: pickOld.replace(/^\/+/, ""),
                    newFile: pickNew.replace(/^\/+/, ""),
                  });
                  setViewing(true);
                }}
              >
                Compare
              </button>
            </div>
          </div>
        )}
      </aside>

      <main className="demo-main">
        <button type="button" className="demo-link demo-back" onClick={backToList}>
          ← Back
        </button>
        {compare ? (
          <PdfCompare
            className="demo-viewer"
            key={compare.id}
            oldUrl={`/${compare.oldFile}`}
            newUrl={`/${compare.newFile}`}
            oldTitle={`${compare.label} — Old`}
            newTitle={`${compare.label} — New`}
          />
        ) : (
          <>
            {searchable && open && (
              <VersionBanner
                key={`versions-${open.notice.id}`}
                notice={open.notice}
                onOpen={(notice) => openNotice(notice, 1)}
              />
            )}
            {searchable && open && (
              <NoticeTables
                key={open.notice.id}
                notice={open.notice}
                onOpenPage={(page) => openNotice(open.notice, page)}
              />
            )}
            <div className="demo-viewer">
              {open ? (
                <PdfViewer
                  key={open.navigation}
                  url={open.notice.fileUrl}
                  title={open.notice.title}
                  fileName={open.notice.title}
                  initialPage={open.page}
                  onPageChange={(page) => rememberPage(open, page)}
                  initialZoom={savedZoom}
                  onZoomChange={handleZoomChange}
                  fillable={Boolean(open.notice.fillable)}
                  signature={open.notice.signature}
                />
              ) : (
                <p className="demo-empty">
                  {notices?.length === 0 ? "No notices yet." : "Loading…"}
                </p>
              )}
            </div>
          </>
        )}
      </main>
    </div>
  );
}
