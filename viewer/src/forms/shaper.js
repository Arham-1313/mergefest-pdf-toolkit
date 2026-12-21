// Shapes Hindi, and any other text that needs it, with HarfBuzz (issue #78).
//
// This file is a chunk of its own, loaded the first time someone types text
// that the standard PDF font can't write. It fetches harfbuzz.wasm and the
// Noto font from the folder the app gives to setHindiAssetsUrl(), so neither
// is ever imported as a module: webpack 4 can't build wasm imports. We call
// the wasm's own functions directly rather than through harfbuzzjs's
// JavaScript, which webpack 4 can't build either.

// The files in the folder, as the library build copies them to dist/hindi.
export const HINDI_FILES = {
  wasm: "harfbuzz.wasm",
  font: "NotoSansDevanagari-Regular.ttf",
};

function view(bytes) {
  return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
}

function copyInto(hb, bytes) {
  const pointer = hb.malloc(bytes.length);
  new Uint8Array(hb.memory.buffer).set(bytes, pointer);
  return pointer;
}

async function fetchBytes(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Couldn't load ${url}: ${response.status}`);
  return response.arrayBuffer();
}

// Loads the shaper from baseUrl, the folder with harfbuzz.wasm and the font.
export async function loadHindiShaper(baseUrl) {
  const folder = baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/`;
  const [wasm, font] = await Promise.all([
    fetchBytes(folder + HINDI_FILES.wasm),
    fetchBytes(folder + HINDI_FILES.font),
  ]);
  return loadShaper(wasm, new Uint8Array(font));
}

// Shapes text with harfbuzz.wasm. Gives { shape, nominalGlyph, advance, upem,
// metrics, fontBytes }.
// shape(text) returns the clusters left to right:
// [{ text, glyphs: [{ gid, advance, dx, dy }] }], with positions in font units.
export async function loadShaper(shapeWasm, fontBytes) {
  let memory;
  const stop = () => {
    throw new Error("HarfBuzz stopped");
  };
  const { instance } = await WebAssembly.instantiate(shapeWasm, {
    env: {
      _emscripten_runtime_keepalive_clear() {},
      _setitimer_js: () => 0,
      _abort_js: stop,
      emscripten_resize_heap(size) {
        try {
          memory.grow(Math.ceil((size - memory.buffer.byteLength) / 65536));
          return 1;
        } catch {
          return 0;
        }
      },
    },
    wasi_snapshot_preview1: { proc_exit: stop },
  });
  const hb = instance.exports;
  memory = hb.memory;
  hb.__wasm_call_ctors();

  const fontPointer = copyInto(hb, fontBytes);
  // 2 is HB_MEMORY_MODE_WRITABLE: HarfBuzz uses the bytes where they are.
  const blob = hb.hb_blob_create(fontPointer, fontBytes.length, 2, 0, 0);
  const face = hb.hb_face_create(blob, 0);
  const font = hb.hb_font_create(face);
  const upem = hb.hb_face_get_upem(face);
  const glyphOut = hb.malloc(4);

  function nominalGlyph(codePoint) {
    if (!hb.hb_font_get_nominal_glyph(font, codePoint, glyphOut)) return 0;
    return new DataView(memory.buffer).getUint32(glyphOut, true);
  }

  function advance(gid) {
    return hb.hb_font_get_glyph_h_advance(font, gid);
  }

  function shape(text) {
    const buffer = hb.hb_buffer_create();
    const textPointer = hb.malloc(text.length * 2 + 2);
    let data = new DataView(memory.buffer);
    for (let i = 0; i < text.length; i++) {
      data.setUint16(textPointer + i * 2, text.charCodeAt(i), true);
    }
    hb.hb_buffer_add_utf16(buffer, textPointer, text.length, 0, text.length);
    hb.hb_buffer_guess_segment_properties(buffer);
    hb.hb_shape(font, buffer, 0, 0);

    const count = hb.hb_buffer_get_length(buffer);
    const infos = hb.hb_buffer_get_glyph_infos(buffer, 0);
    const positions = hb.hb_buffer_get_glyph_positions(buffer, 0);
    // Shaping can grow the memory, which replaces its buffer.
    data = new DataView(memory.buffer);
    const clusters = [];
    for (let i = 0; i < count; i++) {
      // hb_glyph_info_t and hb_glyph_position_t are both 20 bytes.
      const info = infos + i * 20;
      const position = positions + i * 20;
      const start = data.getUint32(info + 8, true);
      const last = clusters[clusters.length - 1];
      if (!last || last.start !== start) clusters.push({ start, glyphs: [] });
      clusters[clusters.length - 1].glyphs.push({
        gid: data.getUint32(info, true),
        advance: data.getInt32(position, true),
        dx: data.getInt32(position + 8, true),
        dy: data.getInt32(position + 12, true),
      });
    }
    hb.hb_buffer_destroy(buffer);
    hb.free(textPointer);

    return clusters.map((cluster, i) => ({
      text: text.slice(
        cluster.start,
        i + 1 < clusters.length ? clusters[i + 1].start : text.length,
      ),
      glyphs: cluster.glyphs,
    }));
  }

  return { shape, nominalGlyph, advance, upem, metrics: fontMetrics(fontBytes), fontBytes };
}

// The tables of a TrueType font, by tag: { offset, length } in its bytes.
export function readTables(fontBytes) {
  const data = view(fontBytes);
  const tables = {};
  for (let i = 0; i < data.getUint16(4); i++) {
    const record = 12 + i * 16;
    const tag = String.fromCharCode(...fontBytes.subarray(record, record + 4));
    tables[tag] = { offset: data.getUint32(record + 8), length: data.getUint32(record + 12) };
  }
  return tables;
}

// The font's box and vertical metrics, scaled to 1000 units, for its
// FontDescriptor. Read from the whole font, as the subset has no OS/2 table.
function fontMetrics(fontBytes) {
  const data = view(fontBytes);
  const tables = {};
  for (const [tag, { offset }] of Object.entries(readTables(fontBytes))) tables[tag] = offset;
  const head = tables.head;
  const scale = 1000 / data.getUint16(head + 18);
  const at = (offset) => Math.round(data.getInt16(offset) * scale);
  const os2 = tables["OS/2"];
  return {
    bbox: [at(head + 36), at(head + 38), at(head + 40), at(head + 42)],
    ascent: at(tables.hhea + 4),
    descent: at(tables.hhea + 6),
    // sCapHeight is in OS/2 version 2 and later.
    capHeight: os2 !== undefined && data.getUint16(os2) >= 2 ? at(os2 + 88) : at(tables.hhea + 4),
  };
}
