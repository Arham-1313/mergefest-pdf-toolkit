import fs from "node:fs";
import path from "node:path";

const distDemo = path.resolve("dist-demo");
const indexHtml = fs.readFileSync(path.join(distDemo, "index.html"), "utf8");
const match = indexHtml.match(/<script[^>]+src="([^"]+\.js)"/);
if (!match) {
  console.error("Could not find entry script in dist-demo/index.html");
  process.exit(1);
}

const entryRel = match[1].replace(/^\/+/, "");
const entryCode = fs.readFileSync(path.join(distDemo, entryRel), "utf8");
const forbidden = ["PDFDocumentProxy", "PDFPageProxy"];
for (const marker of forbidden) {
  if (entryCode.includes(marker)) {
    console.error(`Entry bundle ${entryRel} must not contain PDF.js (${marker})`);
    process.exit(1);
  }
}

const assetsDir = path.join(distDemo, "assets");
const hasLazyPdfChunk = fs
  .readdirSync(assetsDir)
  .some(
    (name) =>
      name.endsWith(".js") &&
      path.posix.join("assets", name) !== entryRel &&
      fs.readFileSync(path.join(assetsDir, name), "utf8").includes("PDFDocumentProxy"),
  );

if (!hasLazyPdfChunk) {
  console.error("Expected a separate lazy-loaded PDF.js chunk in dist-demo/assets/");
  process.exit(1);
}

console.log(`OK: ${entryRel} does not bundle PDF.js.`);
