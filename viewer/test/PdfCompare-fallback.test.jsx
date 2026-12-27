// @vitest-environment jsdom
import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import PdfCompare from "../src/PdfCompare.jsx";
import useCompare from "../src/useCompare.js";

vi.mock("../src/PdfViewer.jsx", () => ({ default: () => null }));
vi.mock("../src/useDocument.js", () => ({ default: () => ({ pdf: {} }) }));
vi.mock("../src/useCompare.js", () => ({ default: vi.fn() }));

afterEach(cleanup);

const result = {
  status: "ok",
  summary: { added: 0, removed: 0, changed: 1 },
  changes: [{ id: 1, type: "changed", oldBoxes: [], newBoxes: [], oldPage: 1, newPage: 1 }],
};

describe("PdfCompare precision message", () => {
  it("warns when the result uses the line-level fallback", () => {
    vi.mocked(useCompare).mockReturnValue({
      loading: false,
      result: { ...result, truncated: true },
    });
    render(<PdfCompare oldUrl="old.pdf" newUrl="new.pdf" />);
    expect(screen.getByText(/Change 1 of 1.*line-level comparison \(less precise\)/)).toBeTruthy();
  });

  it("keeps the normal word-level status unchanged", () => {
    vi.mocked(useCompare).mockReturnValue({ loading: false, result });
    render(<PdfCompare oldUrl="old.pdf" newUrl="new.pdf" />);
    expect(screen.getByText("Change 1 of 1 (0 added, 0 removed, 1 changed)")).toBeTruthy();
    expect(screen.queryByText(/less precise/)).toBeNull();
  });
});
