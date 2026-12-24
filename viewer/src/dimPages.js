import { useEffect, useState } from "react";

// "Dim pages": whether the pages are shown light on dark, for reading at
// night. How they're dimmed is in dimColors.js.

// The reader's choice, kept for every viewer on the site. Storage can throw
// (blocked cookies, some private windows, a full quota), so the choice is
// also kept in memory and still holds until the page is reloaded.
const STORAGE_KEY = "ptk-dim-pages";
let remembered;
const listeners = new Set();

function readStorage() {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    if (value === "true") return true;
    if (value === "false") return false;
  } catch {
    // Fall back to what's in memory.
  }
  return null;
}

/** true or false once the reader has chosen, null before that. */
export function readDimPages() {
  if (remembered === undefined) remembered = typeof window === "undefined" ? null : readStorage();
  return remembered;
}

export function saveDimPages(value) {
  remembered = value;
  try {
    window.localStorage.setItem(STORAGE_KEY, String(value));
  } catch {
    // Remembered in memory only.
  }
  listeners.forEach((listener) => listener(value));
}

// For tests: forget the choice kept in memory, as if the page had reloaded.
export function resetDimPagesForTests() {
  remembered = undefined;
}

/**
 * The reader's choice, kept in step across the viewers on the page (both
 * sides of a comparison) and across tabs.
 */
export function useDimPagesChoice() {
  const [choice, setChoice] = useState(readDimPages);

  useEffect(() => {
    listeners.add(setChoice);
    function onStorage(event) {
      if (event.key !== STORAGE_KEY) return;
      remembered = undefined;
      setChoice(readDimPages());
    }
    window.addEventListener("storage", onStorage);
    return () => {
      listeners.delete(setChoice);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  return choice;
}

const DARK_QUERY = "(prefers-color-scheme: dark)";

function queryDark() {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.(DARK_QUERY).matches);
}

/** Whether a viewer with this `theme` is dark, the same way viewer.css decides. */
export function useThemeIsDark(theme) {
  const [systemDark, setSystemDark] = useState(queryDark);

  // Followed even when the theme isn't "auto", so it's right if it becomes so.
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const query = window.matchMedia(DARK_QUERY);
    const onChange = () => setSystemDark(query.matches);
    // Safari before 14 only has addListener.
    if (query.addEventListener) {
      query.addEventListener("change", onChange);
      return () => query.removeEventListener("change", onChange);
    }
    query.addListener(onChange);
    return () => query.removeListener(onChange);
  }, []);

  // Like viewer.css: "auto" or no theme follows the system, any other value is light.
  return theme === "dark" || ((theme === "auto" || theme == null) && systemDark);
}
