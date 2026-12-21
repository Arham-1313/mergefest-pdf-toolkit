import React, { useEffect, useRef, useState } from "react";

import { MISSING_HINDI_MESSAGE } from "./errors.js";
import { useStore } from "./store.js";

// Drawn like the toolbar's own icons (see Toolbar.jsx and .ptk-icon): 24 x 24,
// stroked with the text colour.
function Icon({ path }) {
  return (
    <svg className="ptk-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
      <path d={path} />
    </svg>
  );
}

const PENCIL = "M4 20v-4L15 5l4 4L8 20H4ZM13 7l4 4";
const TEXT = "M5 7V4h14v3M12 4v16M9 20h6";
const TICK = "m5 12 5 5L20 7";

// Like the toolbar's guard(): a button that can't be used right now keeps
// focus, so it gets aria-disabled instead of disabled.
function guard(unavailable, action) {
  return {
    "aria-disabled": unavailable ? "true" : undefined,
    onClick: unavailable ? undefined : action,
  };
}

// "Fill in" and Download, at the end of the toolbar.
export function ToolbarButtons({ form, compact, ready, downloadName, downloadIcon, url }) {
  const { filling, saving } = useStore(form.store);
  const downloadLabel = saving ? "Saving…" : "Download";
  return (
    <>
      <button
        type="button"
        className={
          compact ? "ptk-button ptk-fill-toggle" : "ptk-button ptk-fill-toggle ptk-labelled"
        }
        aria-pressed={filling}
        {...guard(!ready, () => form.setFilling(!filling))}
        aria-label={compact ? "Fill in" : undefined}
        title={compact ? "Fill in" : undefined}
      >
        <Icon path={PENCIL} />
        {!compact && "Fill in"}
      </button>
      {/* Saves a filled-in copy instead of the file as it is. */}
      <button
        type="button"
        className="ptk-button ptk-download"
        {...guard(!ready || saving, () => form.download({ fileName: downloadName, url }))}
        aria-label={compact ? downloadLabel : undefined}
        title={compact ? downloadLabel : undefined}
      >
        {downloadIcon}
        {!compact && downloadLabel}
      </button>
    </>
  );
}

const TOOLS = [
  ["text", "Text", TEXT],
  ["tick", "Tick", TICK],
];

// Short enough to sit beside the tools on a phone, or go under them.
const HINTS = {
  text: "Click or tap where the text goes.",
  tick: "Click or tap where the tick goes.",
};

// Under the toolbar: the Fill in tools, and messages about the form.
export function Bar({ form }) {
  const { filling, tool, notice, hindi } = useStore(form.store);
  // A failed download says the same itself, so the two aren't shown at once.
  const hindiProblem = !notice?.error && hindi;
  return (
    <>
      {form.xfaOnly && (
        <div className="ptk-notice" role="status">
          This form was made with XFA, which can&apos;t be filled in here. Download it and open it
          in Adobe Acrobat Reader.
        </div>
      )}
      {filling && (
        <div className="ptk-notice ptk-fillbar" role="group" aria-label="Fill in">
          <div className="ptk-fill-tools">
            {TOOLS.map(([name, label, path]) => (
              <button
                key={name}
                type="button"
                className="ptk-notice-button"
                aria-pressed={tool === name}
                onClick={() => form.setTool(name)}
              >
                <Icon path={path} />
                {label}
              </button>
            ))}
          </div>
          <span className="ptk-fill-hint">{HINTS[tool]}</span>
        </div>
      )}
      {hindiProblem === "missing" && (
        <div className="ptk-notice ptk-notice-error" role="alert">
          {MISSING_HINDI_MESSAGE}
        </div>
      )}
      {hindiProblem === "failed" && (
        <div className="ptk-notice ptk-notice-error" role="alert">
          <span>
            The Hindi font couldn&apos;t be loaded, so Hindi and ₹ can&apos;t be saved in a copy
            yet.
          </span>
          <button type="button" className="ptk-notice-button" onClick={() => form.retryHindi()}>
            Try again
          </button>
        </div>
      )}
      {notice?.signed && (
        <div className="ptk-notice" role="alert">
          <span>
            This PDF is digitally signed. A filled-in copy is a changed file, so its signature
            won&apos;t be valid any more.
          </span>
          <button
            type="button"
            className="ptk-notice-button"
            onClick={() =>
              form.download({ fileName: notice.fileName, url: notice.url, confirmed: true })
            }
          >
            Download anyway
          </button>
          <button
            type="button"
            className="ptk-notice-button"
            onClick={() => form.dismissNotice()}
            autoFocus
          >
            Cancel
          </button>
        </div>
      )}
      {notice?.error && (
        <div className="ptk-notice ptk-notice-error" role="alert">
          <span>Couldn&apos;t save a filled-in copy. {notice.error}</span>
          {/* Only for failures that may pass, like a lost connection while
              loading the code that writes the copy. A protected PDF stays one. */}
          {notice.retry && (
            <button
              type="button"
              className="ptk-notice-button"
              onClick={() => form.download({ ...notice.retry, confirmed: true })}
            >
              Try again
            </button>
          )}
        </div>
      )}
    </>
  );
}

// Words a narrow viewer shows in one line, and screen readers get in full.
// The short ones are hidden from screen readers, and the long ones only
// hidden from view (see .ptk-form-footer-short in viewer.css).
function Words({ long, short }) {
  return (
    <>
      <span className="ptk-form-footer-long">{long}</span>
      <span className="ptk-form-footer-short" aria-hidden="true">
        {short}
      </span>
    </>
  );
}

// Under the pages: where what's filled in is kept, "Don't keep on this
// computer", and Clear, which asks first. A narrow viewer shows it in one
// line, with shorter words.
export function Footer({ form }) {
  const { keep, keepFailed } = useStore(form.store);
  const [asking, setAsking] = useState(false);
  const [said, setSaid] = useState("");
  const clearButton = useRef(null);
  // Focus goes back to Clear when the question goes, not when it first shows.
  const asked = useRef(false);
  useEffect(() => {
    if (asking) asked.current = true;
    else if (asked.current) clearButton.current?.focus();
  }, [asking]);

  let where;
  let short = "Never sent anywhere";
  if (!keep) where = "What you fill in is only kept until this page is closed or reloaded.";
  else if (keepFailed) {
    where = "This browser won't keep what you fill in, so reloading the page loses it.";
    short = "Lost if you reload. Never sent";
  } else where = "What you fill in is kept in this tab until you close it.";

  return (
    <div
      className={asking ? "ptk-form-footer ptk-form-footer-asking" : "ptk-form-footer"}
      role="group"
      aria-label="What you fill in"
    >
      <span className="ptk-form-footer-text">
        <Words long={`${where} It's never sent anywhere.`} short={short} />
      </span>
      {/* With storage refused, nothing is kept either way. */}
      {(!keepFailed || !keep) && (
        <label className="ptk-form-footer-keep">
          <input
            type="checkbox"
            checked={!keep}
            onChange={(event) => form.setKeep(!event.target.checked)}
          />
          {/* One span, so the label's gap doesn't widen the space. The space
              stays outside the inner span: some accessible-name calculators
              drop one at the start of an element. */}
          <span>
            Don&apos;t keep <span className="ptk-form-footer-long">on this computer</span>
          </span>
        </label>
      )}
      {asking ? (
        <span className="ptk-form-footer-ask">
          <span>
            <Words long="Clear everything you've typed and added?" short="Clear everything?" />
          </span>
          <button
            type="button"
            className="ptk-notice-button"
            onClick={() => {
              form.clear();
              setSaid("Cleared everything you'd typed and added.");
              setAsking(false);
            }}
          >
            Clear
          </button>
          <button
            type="button"
            className="ptk-notice-button"
            onClick={() => setAsking(false)}
            autoFocus
          >
            Cancel
          </button>
        </span>
      ) : (
        <button
          type="button"
          ref={clearButton}
          className="ptk-notice-button"
          onClick={() => {
            setSaid("");
            setAsking(true);
          }}
        >
          Clear
        </button>
      )}
      <span className="ptk-visually-hidden" role="status">
        {said}
      </span>
    </div>
  );
}
