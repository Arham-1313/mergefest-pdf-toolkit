import React from "react";
import ReactDOM from "react-dom";
import { PdfViewer, setHindiAssetsUrl, setWorkerSrc } from "pdf-toolkit-viewer";
import "pdf-toolkit-viewer/dist/pdf-toolkit-viewer.css";

setWorkerSrc("pdf.worker.min.mjs");
setHindiAssetsUrl("hindi/");

function App() {
  return React.createElement(
    "div",
    { style: { height: "100vh" } },
    React.createElement(PdfViewer, { url: "sample.pdf", fillable: true }),
  );
}

ReactDOM.render(React.createElement(App), document.getElementById("root"));
