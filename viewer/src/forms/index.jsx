// Filling in PDF forms. PdfViewer loads this chunk with import() only when it
// has the fillable prop, so apps that don't use forms never download it.
// pdf-lib, which writes the filled-in copy, is loaded on the first download.
// HarfBuzz and the Hindi font are loaded the first time someone types text
// the standard PDF font can't write, like Hindi or ₹.
//
// What's typed and added is never sent anywhere. It's kept in the tab's
// sessionStorage, so a reload doesn't lose it, unless the person turns on
// "Don't keep on this computer" (see keep.js).

import React from "react";

import { isEmpty } from "./added.js";
import { needsShaping } from "./charset.js";
import { downloadBytes, fileNameFromUrl } from "./download.js";
import { FormSaveError, MISSING_HINDI_MESSAGE } from "./errors.js";
import { showFields } from "./fields.js";
import { Bar, Footer, ToolbarButtons } from "./FillTools.jsx";
import { createKeeper } from "./keep.js";
import PageLayer from "./PageLayer.jsx";
import { createStore } from "./store.js";

// What went wrong and where, for the console. Not the message: it could
// quote what was typed, and apps often send the console to an error service.
function logSaveError(error) {
  const name = typeof error?.name === "string" ? error.name : "Error";
  let stack = typeof error?.stack === "string" ? error.stack : "";
  const message = typeof error?.message === "string" ? error.message : "";
  if (message) stack = stack.split(message).join("…");
  console.error(`Couldn't save a filled-in copy (${name}).`, stack);
}

// Reads what the viewer needs to know about the document's form, and returns
// the form: its store, what the pages and toolbar call, and the components
// PdfViewer and PdfPage show. hindiAssetsUrl() gives the folder the app set
// with setHindiAssetsUrl(), if any. url is the file's address, which says
// whose values to bring back after a reload.
export async function openForm(pdf, pdfjs, { hindiAssetsUrl = () => undefined, url } = {}) {
  const [metadata, fieldObjects] = await Promise.all([
    pdf.getMetadata().catch(() => null),
    pdf.getFieldObjects().catch(() => null),
  ]);
  const info = metadata?.info ?? {};
  const storage = pdf.annotationStorage;

  // Brings back what was filled in before a reload, before any field is shown.
  const keeper = createKeeper({
    url,
    fingerprints: pdf.fingerprints,
    pageCount: pdf.numPages,
    fieldObjects,
  });
  const kept = keeper.open();
  for (const [id, value] of kept.values) storage.setValue(id, { value });
  let lastId = 0;
  const withId = (item) => {
    lastId += 1;
    return { ...item, id: `added-${lastId}` };
  };

  const store = createStore({
    // "Fill in" mode, where clicks on a page add text or ticks.
    filling: false,
    tool: "text",
    // Added text and ticks, in PDF points (see added.js).
    items: kept.items.map(withId),
    // The item to focus once it's on screen.
    focusId: null,
    saving: false,
    notice: null,
    // HarfBuzz and the Hindi font: null until needed, then "loading",
    // "ready", "failed", or "missing" when the app hasn't said where they are.
    hindi: null,
    // Whether what's filled in is kept in the tab ("Don't keep on this
    // computer" is off), and whether the browser refused to keep it.
    keep: kept.keep,
    keepFailed: !kept.available,
    // Counts Clears, so the pages show their fields from the file again.
    cleared: 0,
  });
  let shaperLoad = null;
  let reportedMissing = false;

  // Keeps the values and items, once for any number of changes in a row.
  let keepQueued = false;
  function keepSoon() {
    if (keepQueued) return;
    keepQueued = true;
    Promise.resolve().then(() => {
      keepQueued = false;
      keepNow();
    });
  }
  function keepNow() {
    const { keep, items, keepFailed } = store.get();
    if (!keep) return;
    const failed = !keeper.save(storage, items);
    if (failed !== keepFailed) store.update({ keepFailed: failed });
  }
  let keptItems = store.get().items;
  store.subscribe(() => {
    const { items } = store.get();
    if (items === keptItems) return;
    keptItems = items;
    keepSoon();
  });

  // Loads HarfBuzz and the font, once. A failed load is tried again next time.
  function loadShaper() {
    const url = hindiAssetsUrl();
    if (typeof url !== "string" || url === "") {
      if (!reportedMissing) {
        reportedMissing = true;
        console.error(MISSING_HINDI_MESSAGE);
      }
      if (store.get().hindi !== "missing") store.update({ hindi: "missing" });
      return Promise.reject(new FormSaveError(MISSING_HINDI_MESSAGE));
    }
    if (!shaperLoad) {
      store.update({ hindi: "loading" });
      shaperLoad = import("./shaper.js")
        .then(({ loadHindiShaper }) => loadHindiShaper(url))
        .then(
          (shaper) => {
            store.update({ hindi: "ready" });
            return shaper;
          },
          (error) => {
            shaperLoad = null;
            console.error("Couldn't load the Hindi font.", error);
            store.update({ hindi: "failed" });
            const failed = new Error(
              "The Hindi font couldn't be loaded, so Hindi and ₹ can't be saved in a copy.",
            );
            failed.name = "HindiLoadError";
            throw failed;
          },
        );
    }
    return shaperLoad;
  }

  const form = {
    // XFA forms without AcroForm fields can't be filled in by PDF.js.
    xfaOnly: Boolean(info.IsXFAPresent && !info.IsAcroFormPresent),
    // Saving rewrites the file, which breaks any digital signature in it.
    signed: Boolean(info.IsSignaturesPresent),
    store,

    // Options for page.render(). Fields are left off the page's canvas and
    // drawn by the field layer instead; check boxes and radio buttons are
    // drawn into canvasMap for the layer to show.
    drawOptions(canvasMap) {
      return { annotationMode: pdfjs.AnnotationMode.ENABLE_FORMS, annotationCanvasMap: canvasMap };
    },

    showFields: (params) => showFields(pdfjs, { storage, fieldObjects }, params),

    setFilling(filling) {
      // Leaving the mode drops text boxes left empty.
      store.update(({ items }) => ({
        filling,
        items: filling ? items : items.filter((item) => !isEmpty(item)),
      }));
    },
    setTool(tool) {
      store.update({ tool });
    },
    addItem(item) {
      const added = withId(item);
      store.update(({ items }) => ({ items: [...items, added], focusId: added.id }));
      return added.id;
    },
    // Called with text as it's typed, in a field or added text. The first
    // text that needs it starts loading the shaper, so saving doesn't wait,
    // or says straight away that it can't be loaded.
    textTyped(text) {
      if (store.get().hindi === null && needsShaping(text)) loadShaper().catch(() => {});
    },
    retryHindi() {
      loadShaper().catch(() => {});
    },
    updateItem(id, change) {
      if (typeof change.text === "string") form.textTyped(change.text);
      store.update(({ items }) => ({
        items: items.map((item) => (item.id === id ? { ...item, ...change } : item)),
      }));
    },
    removeItem(id) {
      store.update(({ items }) => ({ items: items.filter((item) => item.id !== id) }));
    },
    focused(id) {
      if (store.get().focusId === id) store.update({ focusId: null });
    },
    dismissNotice() {
      store.update({ notice: null });
    },
    // Called after a field changes. PDF.js has already put the new value in
    // annotation storage by then.
    fieldChanged() {
      keepSoon();
    },
    // "Don't keep on this computer" off (keep) or on.
    setKeep(keep) {
      const failed = !keeper.setKeep(keep);
      store.update({ keep, keepFailed: failed });
      if (keep && !failed) keepNow();
    },
    // Forgets everything typed and added, here and in the tab's storage. The
    // fields go back to what the file has in them.
    clear() {
      const values = storage.serializable.map;
      if (values) for (const id of [...values.keys()]) storage.remove(id);
      keeper.forget();
      keptItems = [];
      store.update(({ cleared, hindi }) => ({
        items: keptItems,
        focusId: null,
        notice: null,
        cleared: cleared + 1,
        // A message about Hindi was about text that's gone now.
        hindi: hindi === "missing" || hindi === "failed" ? null : hindi,
      }));
    },

    // Saves a filled-in copy without scripts, as fileName or a name taken
    // from url. The bytes come from PDF.js, so nothing is fetched again.
    async download({ fileName, url, confirmed = false }) {
      if (form.signed && !confirmed) {
        store.update({ notice: { signed: true, fileName, url } });
        return;
      }
      store.update({ notice: null, saving: true });
      try {
        const [{ fillCopy }, data] = await Promise.all([import("./save.js"), pdf.getData()]);
        const values = storage.serializable.map ?? new Map();
        const bytes = await fillCopy(data, values, store.get().items, { getShaper: loadShaper });
        downloadBytes(bytes, fileName ?? fileNameFromUrl(url));
        store.update({ saving: false });
      } catch (error) {
        // A FormSaveError is about the file or the app's setup (it's
        // protected, say), so trying again can't help. Anything else, like a
        // lost connection while loading pdf-lib or the Hindi font, may pass.
        const known = error.name === "FormSaveError";
        if (!known && error.name !== "HindiLoadError") logSaveError(error);
        const message =
          known || error.name === "HindiLoadError"
            ? error.message
            : "Something went wrong while writing it.";
        store.update({
          saving: false,
          notice: known ? { error: message } : { error: message, retry: { fileName, url } },
        });
      }
    },
  };

  form.PageLayer = function FormPageLayer(props) {
    return <PageLayer form={form} {...props} />;
  };
  form.ToolbarButtons = function FormToolbarButtons(props) {
    return <ToolbarButtons form={form} {...props} />;
  };
  form.Bar = function FormBar() {
    return <Bar form={form} />;
  };
  form.Footer = function FormFooter() {
    return <Footer form={form} />;
  };

  // Text brought back that needs the Hindi font gets it ready, as if typed.
  for (const [, value] of kept.values) if (typeof value === "string") form.textTyped(value);
  for (const item of kept.items) if (item.type === "text") form.textTyped(item.text);
  return form;
}
