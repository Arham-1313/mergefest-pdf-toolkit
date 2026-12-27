import React from "react";

let nextContentsId = 0;

function Chevron() {
  return (
    <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
      <path d="m9 18 6-6-6-6" />
    </svg>
  );
}

function Target({ entry, onChoose }) {
  if (entry.dest) {
    return (
      <button
        type="button"
        className="ptk-contents-entry ptk-contents-action"
        dir="auto"
        onClick={() => onChoose(entry)}
      >
        {entry.title}
      </button>
    );
  }
  if (entry.url) {
    const website = entry.url.startsWith("mailto:") ? null : "_blank";
    return (
      <a
        className="ptk-contents-entry ptk-contents-action"
        dir="auto"
        href={entry.url}
        target={website}
        rel="noopener noreferrer"
      >
        {entry.title}
        <span className="ptk-visually-hidden">{website ? " (opens a website)" : " (email)"}</span>
      </a>
    );
  }
  // An entry that goes nowhere is still shown, so the outline reads as written.
  return (
    <span className="ptk-contents-entry ptk-contents-plain" dir="auto">
      {entry.title}
    </span>
  );
}

// Only the entries that are open have their own entries in the page, so a
// long outline costs what the reader has opened.
function Entries({ items, level, prefix, expanded, onToggle, onChoose }) {
  return (
    <ul role="list" className="ptk-contents-list">
      {items.map((entry) => {
        const open = expanded.has(entry.id);
        const childrenId = `${prefix}-${entry.id}`;
        return (
          <li key={entry.id}>
            <div className="ptk-contents-row" style={{ "--ptk-level": level }}>
              {entry.items.length > 0 ? (
                <button
                  type="button"
                  className="ptk-contents-toggle ptk-contents-action"
                  aria-expanded={open ? "true" : "false"}
                  aria-controls={childrenId}
                  aria-label={`Sections of ${entry.title}`}
                  onClick={() => onToggle(entry.id)}
                >
                  <Chevron />
                </button>
              ) : (
                <span className="ptk-contents-toggle" aria-hidden="true" />
              )}
              <Target entry={entry} onChoose={onChoose} />
            </div>
            {open && entry.items.length > 0 && (
              <div id={childrenId}>
                <Entries
                  items={entry.items}
                  level={level + 1}
                  prefix={prefix}
                  expanded={expanded}
                  onToggle={onToggle}
                  onChoose={onChoose}
                />
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export default function Contents({
  id,
  items,
  open,
  overlay,
  expanded,
  onToggle,
  onChoose,
  onClose,
}) {
  const panel = React.useRef(null);
  // useId needs React 18, and the viewer still supports 16.8.
  const [prefix] = React.useState(() => `ptk-contents-${(nextContentsId += 1)}`);
  const headingId = `${prefix}-heading`;

  // Opening moves focus to the first entry you can choose, so the keyboard
  // and a screen reader start in the contents and not behind it.
  React.useEffect(() => {
    if (!open || !panel.current) return;
    const first =
      panel.current.querySelector("button.ptk-contents-entry, a.ptk-contents-entry") ||
      panel.current.querySelector(".ptk-contents-close");
    first?.focus();
  }, [open]);

  return (
    <nav
      ref={panel}
      id={id}
      className="ptk-contents"
      aria-labelledby={headingId}
      data-overlay={overlay ? "true" : undefined}
      hidden={!open}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.stopPropagation();
        onClose();
      }}
    >
      <div className="ptk-contents-head">
        {/* Not a heading: it would sit between the toolbar and the pages' own headings. */}
        <div id={headingId} className="ptk-contents-title">
          Contents
        </div>
        <button
          type="button"
          className="ptk-button ptk-contents-close"
          aria-label="Close contents"
          title="Close contents"
          onClick={onClose}
        >
          <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
            <path d="m6 6 12 12M18 6 6 18" />
          </svg>
        </button>
      </div>
      <Entries
        items={items}
        level={0}
        prefix={prefix}
        expanded={expanded}
        onToggle={onToggle}
        onChoose={onChoose}
      />
    </nav>
  );
}
