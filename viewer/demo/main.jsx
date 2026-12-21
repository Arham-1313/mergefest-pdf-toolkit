import workerSrc from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import React, { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { setHindiAssetsUrl, setWorkerSrc } from "../src/index.js";
// The viewer's styles, imported by the demo like an app imports
// pdf-toolkit-viewer/style.css. src/index.js imports them too, but a
// production build leaves that out: package.json says only CSS files have
// side effects, so index.js's own imports are dropped.
import "../src/viewer.css";
import App from "./App.jsx";
import "./demo.css";

setWorkerSrc(workerSrc);
// Where demo/vite.config.js serves harfbuzz.wasm and the Hindi font.
setHindiAssetsUrl(`${import.meta.env.BASE_URL}hindi/`);

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
