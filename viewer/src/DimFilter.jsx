import React from "react";

import { dimTables } from "./dimColors.js";

let tables = null;

function tableValues() {
  if (!tables) {
    const { linear, scale, lift } = dimTables();
    tables = { linear: linear.join(" "), scale: scale.join(" "), lift: lift.join(" ") };
  }
  return tables;
}

function Table({ values, result, input }) {
  return (
    <feComponentTransfer in={input} result={result}>
      <feFuncR type="table" tableValues={values} />
      <feFuncG type="table" tableValues={values} />
      <feFuncB type="table" tableValues={values} />
    </feComponentTransfer>
  );
}

/**
 * The SVG filter that dims a page's canvas (see dimColors.js). For each
 * pixel: work out its luminance, look up how much to scale it and how much
 * white to add, then colour * scale + lift. All in sRGB, like the tables.
 *
 * `pictures` (see pictures.js), in fractions of the canvas, are then put back
 * as they were drawn: photos and logos exactly, highlights a little darker.
 * The browser does all of it as it paints; the canvas itself is unchanged.
 */
function DimFilter({ id, pictures = [] }) {
  const { linear, scale, lift } = tableValues();
  return (
    // Not display: none, which would switch the filter off in some browsers.
    <svg className="ptk-dim-filter" aria-hidden="true" focusable="false" width="0" height="0">
      <filter
        id={id}
        colorInterpolationFilters="sRGB"
        x="0"
        y="0"
        width="1"
        height="1"
        // So the pictures' boxes can be given in fractions of the canvas.
        primitiveUnits="objectBoundingBox"
      >
        <Table input="SourceGraphic" values={linear} result="linear" />
        <feColorMatrix
          in="linear"
          type="matrix"
          values="0.2126 0.7152 0.0722 0 0  0.2126 0.7152 0.0722 0 0  0.2126 0.7152 0.0722 0 0  0 0 0 1 0"
          result="luminance"
        />
        <Table input="luminance" values={scale} result="scale" />
        <Table input="luminance" values={lift} result="lift" />
        <feComposite
          in="SourceGraphic"
          in2="scale"
          operator="arithmetic"
          k1="1"
          k2="0"
          k3="0"
          k4="0"
          result="scaled"
        />
        <feComposite
          in="scaled"
          in2="lift"
          operator="arithmetic"
          k1="0"
          k2="1"
          k3="1"
          k4="0"
          result="dimmed"
        />
        {pictures.map((picture, i) => (
          // The page as drawn, cut to the picture's box.
          <feComponentTransfer
            // A page's pictures never change, so their order is a stable key.
            key={i}
            in="SourceGraphic"
            x={picture.left}
            y={picture.top}
            width={picture.width}
            height={picture.height}
            result={`picture${i}`}
            data-kind={picture.kind}
          >
            {picture.kind === "highlight" && (
              <>
                <feFuncR type="linear" slope="0.8" />
                <feFuncG type="linear" slope="0.8" />
                <feFuncB type="linear" slope="0.8" />
              </>
            )}
          </feComponentTransfer>
        ))}
        {pictures.length > 0 && (
          <feMerge>
            <feMergeNode in="dimmed" />
            {pictures.map((picture, i) => (
              <feMergeNode key={i} in={`picture${i}`} />
            ))}
          </feMerge>
        )}
      </filter>
    </svg>
  );
}

const KEYS = ["kind", "left", "top", "width", "height"];

function samePictures(a = [], b = []) {
  return (
    a.length === b.length && a.every((picture, i) => KEYS.every((k) => picture[k] === b[i][k]))
  );
}

// Pages re-render as the reader scrolls; the filter only needs to when it
// changes, or the browser has to set it up again.
export default React.memo(
  DimFilter,
  (before, after) => before.id === after.id && samePictures(before.pictures, after.pictures),
);
