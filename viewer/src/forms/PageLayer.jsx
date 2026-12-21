import React, { useEffect, useRef, useState } from "react";

import {
  isEmpty,
  moveOnScreen,
  newItem,
  TEXT_BASELINE,
  TICK_PATH,
  TICK_STROKE,
  toScreen,
} from "./added.js";
import { useStore } from "./store.js";

// Only drag handles stop the browser's own touch scrolling.
const DRAGGABLE = { touchAction: "none" };

// Arrow keys move an item by 1 point, or 10 with Shift.
const NUDGE = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

// A text box's text starts this many pixels in from its left edge (padding
// and border), and its border is this many pixels thick.
const TEXT_INSET = 3;
const TEXT_BORDER = 1;

function GripIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
      {[3, 9].map((x) =>
        [2, 6, 10].map((y) => (
          <circle key={`${x}-${y}`} cx={x} cy={y} r="1.2" fill="currentColor" />
        )),
      )}
    </svg>
  );
}

function TickIcon() {
  return (
    <svg width="100%" height="100%" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d={TICK_PATH}
        fill="none"
        stroke="currentColor"
        strokeWidth={TICK_STROKE}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// Pointer handlers that report how far the pointer has moved since it went
// down, in pixels. Only the element they're on drags, and it has
// touch-action: none, so swipes elsewhere still scroll the page. A second
// finger coming down means a pinch zoom (see PdfViewer): the drag stops and
// undo() puts the item back where it was.
function useDrag(start, move, undo) {
  const from = useRef(null);
  function stop(target, pointerId) {
    if (!from.current) return;
    window.removeEventListener("pointerdown", from.current.another, true);
    from.current = null;
    target.releasePointerCapture?.(pointerId);
  }
  function end(event) {
    stop(event.currentTarget, event.pointerId);
  }
  useEffect(
    () => () => {
      if (from.current) window.removeEventListener("pointerdown", from.current.another, true);
    },
    [],
  );
  return {
    onPointerDown(event) {
      if (event.button !== 0) return;
      event.preventDefault();
      const target = event.currentTarget;
      const { pointerId } = event;
      target.focus();
      target.setPointerCapture?.(pointerId);
      const another = (other) => {
        if (other.pointerType !== "touch" || other.pointerId === pointerId) return;
        stop(target, pointerId);
        undo();
      };
      if (event.pointerType === "touch") window.addEventListener("pointerdown", another, true);
      from.current = { x: event.clientX, y: event.clientY, another };
      start();
    },
    onPointerMove(event) {
      if (!from.current) return;
      move(event.clientX - from.current.x, event.clientY - from.current.y);
    },
    onPointerUp: end,
    onPointerCancel: end,
  };
}

function AddedItem({ form, item, viewport, pointViewport, scale, filling, focus, onRemoved }) {
  const focusRef = useRef(null);
  const origin = useRef(null);

  useEffect(() => {
    if (!focus || !focusRef.current) return;
    focusRef.current.focus();
    form.focused(item.id);
  }, [focus, form, item.id]);

  const label = item.type === "text" ? "text" : "tick";
  const remove = () => {
    form.removeItem(item.id);
    onRemoved();
  };
  const drag = useDrag(
    () => {
      origin.current = { x: item.x, y: item.y };
    },
    (dx, dy) => form.updateItem(item.id, moveOnScreen(viewport, origin.current, dx, dy)),
    () => form.updateItem(item.id, origin.current),
  );
  const onKeyDown = (event) => {
    const step = NUDGE[event.key];
    if (step) {
      event.preventDefault();
      const by = event.shiftKey ? 10 : 1;
      form.updateItem(item.id, moveOnScreen(pointViewport, item, step[0] * by, step[1] * by));
    } else if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      remove();
    }
  };
  const removeButton = filling && (
    <button
      type="button"
      className="ptk-added-remove"
      aria-label={`Remove ${label}`}
      title={`Remove ${label}`}
      onClick={remove}
    >
      ×
    </button>
  );

  const { left, top } = toScreen(viewport, item);
  const size = item.size * scale;

  if (item.type === "tick") {
    return (
      <div className="ptk-added ptk-added-tick" style={{ left, top, width: size, height: size }}>
        {filling ? (
          <button
            type="button"
            ref={focusRef}
            className="ptk-added-mark"
            aria-label="Tick. Drag it or use the arrow keys to move it."
            onKeyDown={onKeyDown}
            style={DRAGGABLE}
            {...drag}
          >
            <TickIcon />
          </button>
        ) : (
          <span className="ptk-added-mark" role="img" aria-label="Tick">
            <TickIcon />
          </span>
        )}
        {removeButton}
      </div>
    );
  }

  return (
    <div
      className="ptk-added ptk-added-text"
      style={{
        left: left - TEXT_INSET,
        top: top - TEXT_BASELINE * size - TEXT_BORDER,
        fontSize: size,
      }}
    >
      {filling ? (
        <>
          <button
            type="button"
            className="ptk-added-handle"
            aria-label="Move text. Drag it or use the arrow keys."
            title="Move"
            onKeyDown={onKeyDown}
            style={DRAGGABLE}
            {...drag}
          >
            <GripIcon />
          </button>
          <input
            ref={focusRef}
            className="ptk-added-input"
            value={item.text}
            size={Math.max(item.text.length + 1, 8)}
            aria-label={`Text on page ${item.page}`}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => form.updateItem(item.id, { text: event.target.value })}
            onBlur={(event) => {
              // A box left empty goes, unless focus moved to its own buttons.
              if (isEmpty(item) && !event.currentTarget.parentElement.contains(event.relatedTarget))
                form.removeItem(item.id);
            }}
          />
        </>
      ) : (
        <span className="ptk-added-view">{item.text}</span>
      )}
      {removeButton}
    </div>
  );
}

// Everything the form puts on one page: the added text and ticks, and the
// PDF.js field layer above them.
export default function PageLayer({
  form,
  pdf,
  number,
  scale,
  visible,
  canvasMap,
  setRefresh,
  redraw,
}) {
  const layerRef = useRef(null);
  const fieldsRef = useRef(null);
  const fields = useRef(null);
  const fieldsScale = useRef(scale);
  const [page, setPage] = useState(null);
  const { filling, tool, items, focusId, cleared } = useStore(form.store);

  useEffect(() => {
    if (!visible || page) return undefined;
    let cancelled = false;
    pdf.getPage(number).then(
      (loaded) => {
        if (!cancelled) setPage(loaded);
      },
      (error) => {
        if (!cancelled) console.error(`Couldn't read page ${number} for the form.`, error);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pdf, number, visible, page]);

  useEffect(() => {
    if (!page || !visible || !fieldsRef.current) return undefined;
    let cancelled = false;
    let shown = null;
    const at = fieldsScale.current;
    form.showFields({ page, div: fieldsRef.current, scale: at, canvasMap }).then(
      (layer) => {
        if (cancelled) {
          layer.destroy();
          return;
        }
        shown = layer;
        fields.current = layer;
        if (fieldsScale.current !== at) layer.zoom(fieldsScale.current);
      },
      (error) => {
        if (!cancelled) console.error(`Couldn't show the form fields on page ${number}.`, error);
      },
    );
    return () => {
      cancelled = true;
      if (shown) shown.destroy();
      fields.current = null;
    };
    // After Clear (cleared), the fields are made again from the file's values.
  }, [form, page, number, visible, canvasMap, cleared]);

  // The new fields need the page to draw their check boxes and radio buttons
  // again: the drawings are handed over once, to the fields that went.
  const clearedBefore = useRef(cleared);
  useEffect(() => {
    if (clearedBefore.current === cleared) return;
    clearedBefore.current = cleared;
    redraw?.();
  }, [cleared, redraw]);

  useEffect(() => {
    if (fieldsScale.current === scale) return;
    fieldsScale.current = scale;
    fields.current?.zoom(scale);
  }, [scale]);

  // Changes to the fields, so the form can keep them, and get ready for Hindi
  // in time. These run after PDF.js's own listeners on the fields have put the
  // new value in annotation storage. Check boxes and radio buttons store
  // theirs on "change", the rest on "input".
  useEffect(() => {
    const div = fieldsRef.current;
    if (!div) return undefined;
    const typed = (event) => {
      if (typeof event.target.value === "string") form.textTyped(event.target.value);
      form.fieldChanged();
    };
    const changed = () => form.fieldChanged();
    div.addEventListener("input", typed);
    div.addEventListener("change", changed);
    return () => {
      div.removeEventListener("input", typed);
      div.removeEventListener("change", changed);
    };
  }, [form]);

  // The page canvas calls this after drawing, so the check boxes and radio
  // buttons it drew are moved into the fields.
  useEffect(() => {
    setRefresh(() => fields.current?.refresh());
    return () => setRefresh(null);
  }, [setRefresh]);

  const viewport = page ? page.getViewport({ scale }) : null;
  const pointViewport = page ? page.getViewport({ scale: 1 }) : null;
  // Like the page's text, its added items are only in the page while it's
  // loaded, so pages that aren't add nothing to read or to Tab through. They
  // live in the form's store, and come back when the page does.
  const onPage = visible && viewport ? items.filter((item) => item.page === number) : [];
  const adding = filling && visible;

  function addAt(left, top) {
    if (viewport) form.addItem(newItem(viewport, scale, number, tool, left, top));
  }

  // Inside the page's own "Page N of M" group, so the label doesn't repeat it.
  const fillHandlers = adding && {
    tabIndex: 0,
    role: "group",
    "aria-label": `Press Enter to add ${tool === "text" ? "text" : "a tick"} to this page.`,
    onClick(event) {
      if (event.target !== event.currentTarget) return;
      const box = event.currentTarget.getBoundingClientRect();
      addAt(event.clientX - box.left, event.clientY - box.top);
    },
    onKeyDown(event) {
      if (event.target !== event.currentTarget) return;
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      if (viewport) addAt(viewport.width / 2, viewport.height / 2);
    },
  };

  return (
    <>
      <div
        ref={layerRef}
        className={adding ? "ptk-fill-layer ptk-filling" : "ptk-fill-layer"}
        {...fillHandlers}
      >
        {onPage.map((item) => (
          <AddedItem
            key={item.id}
            form={form}
            item={item}
            viewport={viewport}
            pointViewport={pointViewport}
            scale={scale}
            filling={filling}
            focus={focusId === item.id}
            onRemoved={() => layerRef.current?.focus()}
          />
        ))}
      </div>
      <div ref={fieldsRef} className="ptk-fields" />
    </>
  );
}
