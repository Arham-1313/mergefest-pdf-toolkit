// A page's form fields, shown by PDF.js's AnnotationLayer as HTML inputs.

// The viewer doesn't follow links or run named actions from form buttons.
const NO_LINKS = {
  eventBus: null,
  addLinkAttributes() {},
  executeNamedAction() {},
  executeSetOCGState() {},
  getAnchorUrl: () => "#",
  getDestinationHash: () => "#",
  goToDestination() {},
};

// A text field the form works out itself with a script, like a total: PDF.js
// gives it a Calculate action. The viewer never runs scripts, so it would
// stay empty, and PDF.js shows such a field as a picture when the PDF makes it
// read-only. The reader types it instead, and is told why.
export const WORKED_OUT_HINT = "This form would work this out; type it yourself";

function isWorkedOut({ fieldType, actions }) {
  const calculate = actions instanceof Map ? actions.get("Calculate") : actions?.Calculate;
  return fieldType === "Tx" && Array.isArray(calculate) && calculate.length > 0;
}

let hints = 0;

// The hint goes after the field, in the box PDF.js puts it in, and is the
// field's description for screen readers. It shows while the field has focus.
function hintWorkedOut(div, ids) {
  for (const element of div.querySelectorAll("input[data-element-id], textarea[data-element-id]")) {
    if (!ids.has(element.getAttribute("data-element-id"))) continue;
    const hint = document.createElement("span");
    hints += 1;
    hint.id = `ptk-field-hint-${hints}`;
    hint.className = "ptk-field-hint";
    hint.textContent = WORKED_OUT_HINT;
    element.after(hint);
    element.setAttribute("aria-describedby", hint.id);
  }
}

// PDF.js shows a text field that has text in the file with the file's text,
// even when annotation storage holds a newer value: typed before the page was
// scrolled away, or brought back after a reload. The copy would be saved with
// the stored value, so the field is given it too, with an "input" event so
// PDF.js forgets the file's text (it puts that back when the field loses
// focus). The event doesn't bubble: nothing was typed.
function showStoredText(div, storage) {
  for (const element of div.querySelectorAll("input[data-element-id], textarea[data-element-id]")) {
    if (element.type === "checkbox" || element.type === "radio") continue;
    const stored = storage.getRawValue(element.getAttribute("data-element-id"))?.value;
    if (typeof stored !== "string") continue;
    // Like PDF.js, cut to the field's limit.
    const value = element.maxLength > 0 ? stored.slice(0, element.maxLength) : stored;
    if (element.value === value) continue;
    element.value = value;
    element.dispatchEvent(new Event("input"));
  }
}

// PDF.js puts a field's tooltip (/TU, which forms use to say what goes in the
// field) on the box around the field, so the field itself has no name for a
// screen reader. Each one gets the tooltip, or else the field's name in the
// file, unless it has a name already (from a tagged PDF, say).
function nameFields(div) {
  for (const element of div.querySelectorAll("input, textarea, select")) {
    if (element.hasAttribute("aria-label") || element.hasAttribute("aria-labelledby")) continue;
    const name = element.closest("[data-annotation-id]")?.title || element.name;
    if (name) element.setAttribute("aria-label", name);
  }
}

// Puts the page's fields into div. Values are read from and written to the
// document's annotation storage, so they outlive the layer: a page scrolled
// away and back, or zoomed, shows them again. Scripts never run.
export async function showFields(
  pdfjs,
  { storage, fieldObjects },
  { page, div, scale, canvasMap },
) {
  const viewportAt = (at) => page.getViewport({ scale: at }).clone({ dontFlip: true });
  const workedOut = new Set();
  const annotations = (await page.getAnnotations({ intent: "display" }))
    .filter((annotation) => annotation.annotationType === pdfjs.AnnotationType.WIDGET)
    .map((annotation) => {
      if (annotation.checkBox || annotation.radioButton) {
        // The form's own drawing of these has their border (round, for most
        // radio buttons). PDF.js would add a square one around it, which no
        // other reader draws.
        return { ...annotation, borderColor: null };
      }
      if (!isWorkedOut(annotation)) return annotation;
      workedOut.add(annotation.id);
      // An ordinary field to type in, not read-only, and not drawn as a picture.
      return { ...annotation, readOnly: false, hasOwnCanvas: false };
    });
  const layer = new pdfjs.AnnotationLayer({
    div,
    page,
    viewport: viewportAt(scale),
    annotationCanvasMap: canvasMap,
    annotationStorage: storage,
    linkService: NO_LINKS,
  });
  // PDF.js's worker still draws a read-only field on a canvas of its own, as
  // a picture of the field, and the layer would lay it over the input: what's
  // typed would be hidden under it. Fields typed in here don't get it.
  const dropDrawings = () => {
    for (const id of workedOut) canvasMap?.delete(id);
  };
  dropDrawings();
  div.style.setProperty("--total-scale-factor", String(scale));
  await layer.render({
    annotations,
    renderForms: true,
    enableScripting: false,
    hasJSActions: false,
    enableAnnotationEditing: false,
    fieldObjects,
  });
  showStoredText(div, storage);
  nameFields(div);
  hintWorkedOut(div, workedOut);
  return {
    zoom(at) {
      div.style.setProperty("--total-scale-factor", String(at));
      layer.update({ viewport: viewportAt(at) });
    },
    // Shows check boxes and radio buttons the page canvas has just drawn.
    refresh() {
      dropDrawings();
      layer.refreshCanvases();
    },
    destroy() {
      layer.destroy();
    },
  };
}
