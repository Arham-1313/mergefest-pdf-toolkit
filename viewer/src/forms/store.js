import { useEffect, useReducer } from "react";

// The state the form's pieces share: the toolbar buttons, the bar under the
// toolbar, and every page. One store per document, kept by PdfViewer through
// the form object, so pages scrolled away and back find it as they left it.
export function createStore(state) {
  const listeners = new Set();
  return {
    get: () => state,
    update(change) {
      state = { ...state, ...(typeof change === "function" ? change(state) : change) };
      for (const listener of listeners) listener();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

// The store's state, re-rendering when it changes. React 16.8 has no
// useSyncExternalStore, so this subscribes in an effect and catches up on
// anything that changed before it did.
export function useStore(store) {
  const [, rerender] = useReducer((count) => count + 1, 0);
  const state = store.get();
  useEffect(() => {
    const unsubscribe = store.subscribe(rerender);
    if (store.get() !== state) rerender();
    return unsubscribe;
  }, [store, state]);
  return state;
}
