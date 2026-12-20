import React, { useEffect, useState } from "react";

import { highlight } from "./highlight.jsx";
import { loadTables } from "./notices.js";

// A table row as a card, with each heading next to its value, so that it can
// be read on a phone without scrolling sideways.
export function RowCard({ columns, cells, query = "", children }) {
  return (
    <div className="demo-card">
      <dl>
        {columns.map((column, index) => (
          <div key={index}>
            <dt>{column}</dt>
            <dd>{cells[index] ? highlight(cells[index], query) : "–"}</dd>
          </div>
        ))}
      </dl>
      {children}
    </div>
  );
}

export function PageLink({ page, onOpen }) {
  return (
    <button type="button" className="demo-link" onClick={() => onOpen(page)}>
      Open page {page} ›
    </button>
  );
}

// Give it the notice's ID as its key, so it starts empty for each notice.
export function NoticeTables({ notice, onOpenPage }) {
  const [tables, setTables] = useState([]);

  useEffect(() => {
    // Aborted when another notice is opened, so a slow answer is dropped.
    const request = new AbortController();
    loadTables(notice.id, request.signal)
      .then((loaded) => !request.signal.aborted && setTables(loaded))
      .catch(() => {}); // The notice can still be read without them.
    return () => request.abort();
  }, [notice.id]);

  const certain = tables.filter((table) => table.certain);
  const uncertain = tables.filter((table) => !table.certain);
  if (tables.length === 0) return null;

  return (
    <section className="demo-tables" aria-label="Tables in this notice">
      {uncertain.map((table, index) => (
        <p key={index} className="demo-uncertain">
          Page {table.firstPage} has a table we couldn&apos;t read reliably.{" "}
          <PageLink page={table.firstPage} onOpen={onOpenPage} />
        </p>
      ))}
      {certain.length > 0 && (
        <details>
          <summary>
            {certain.length === 1 ? "Read the table" : `Read the ${certain.length} tables`} as cards
          </summary>
          {certain.map((table, index) => (
            <div key={index}>
              {certain.length > 1 && <h2>Table {index + 1}</h2>}
              {table.rows.map((row, number) => (
                <RowCard key={number} columns={table.columns} cells={row.cells}>
                  <PageLink page={row.page} onOpen={onOpenPage} />
                </RowCard>
              ))}
            </div>
          ))}
        </details>
      )}
    </section>
  );
}
