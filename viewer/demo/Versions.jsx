import React, { useEffect, useState } from "react";

import { loadVersions } from "./notices.js";

export function olderVersions(number) {
  return `${number} older version${number === 1 ? "" : "s"}`;
}

/** Says that a notice has been replaced, or lists the ones it replaces. */
export function VersionBanner({ notice, onOpen }) {
  const [versions, setVersions] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    loadVersions(notice.id, controller.signal)
      .then(setVersions)
      .catch(() => {});
    return () => controller.abort();
  }, [notice.id]);

  if (!versions) return null;
  const { replacedBy, replaces } = versions;

  if (replacedBy) {
    return (
      <p className="demo-replaced" role="status">
        <strong>This notice has been replaced.</strong>{" "}
        <button type="button" className="demo-link" onClick={() => onOpen(replacedBy)}>
          Open the latest version: {replacedBy.title}
        </button>
      </p>
    );
  }
  if (replaces.length === 0) return null;
  return (
    <details className="demo-older">
      <summary>{olderVersions(replaces.length)}</summary>
      <ul>
        {replaces.map((older) => (
          <li key={older.id}>
            <button type="button" className="demo-link" onClick={() => onOpen(older)}>
              {older.title}
            </button>{" "}
            ({older.kind === "duplicate" ? "copy" : "replaced"}, uploaded{" "}
            {new Date(older.uploadedAt).toLocaleDateString("en-IN", { dateStyle: "medium" })})
          </li>
        ))}
      </ul>
    </details>
  );
}
