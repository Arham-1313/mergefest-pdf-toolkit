// A reason a filled-in copy can't be saved that trying again won't fix, like
// a protected PDF. The message is shown as it is.
export class FormSaveError extends Error {
  constructor(message) {
    super(message);
    this.name = "FormSaveError";
  }
}

// Like the message for a missing PDF.js worker (see useDocument.js): what the
// reader loses, and what the app's developers have to do.
export const MISSING_HINDI_MESSAGE =
  "The Hindi font is not configured, so Hindi and ₹ can't be saved in a filled-in copy. " +
  "Call setHindiAssetsUrl() before rendering (see the README).";
