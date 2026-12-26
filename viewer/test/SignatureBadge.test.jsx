import { render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it } from "vitest";

import SignatureBadge, { signatureText } from "../src/SignatureBadge.jsx";

const signature = (state, extra = {}) => ({
  state,
  signer: "Asha Verma",
  signatures: [
    {
      state,
      signer: "Asha Verma",
      organization: "Test Institute",
      signedAt: "2026-12-01T10:00:00+00:00",
      timeSource: "timestamp",
    },
  ],
  ...extra,
});

describe("SignatureBadge", () => {
  it.each([
    "verified",
    "unlisted",
    "updated",
    "changed",
    "untrusted",
    "expired",
    "revoked",
    "unchecked",
  ])("names the signer for %s, and never calls a file genuine or official", (state) => {
    const text = signatureText(signature(state));
    expect(text).toContain("Asha Verma");
    expect(text).not.toMatch(/genuine|official|DSC|chain/i);
  });

  it("lists each signature in a disclosure", () => {
    render(<SignatureBadge signature={signature("verified")} />);
    expect(screen.getByRole("group")).toHaveTextContent("Signed by Asha Verma · not changed since");
    expect(screen.getByRole("listitem")).toHaveTextContent(/Test Institute · Signed on/);
  });

  it.each(["unchecked", "updated"])("says the signer is not on the list when %s", (state) => {
    render(<SignatureBadge signature={signature(state, { listed: false })} />);
    expect(screen.getByRole("group")).toHaveTextContent("signer not on this site's list");
  });

  it("says a typed stamp proves nothing", () => {
    render(<SignatureBadge signature={{ state: "stamp", signer: "", signatures: [] }} />);
    expect(screen.getByText(/alone proves nothing/)).toBeInTheDocument();
  });

  it.each([null, undefined, { state: "something new" }])("shows nothing for %s", (value) => {
    const { container } = render(<SignatureBadge signature={value} />);
    expect(container).toBeEmptyDOMElement();
  });
});
