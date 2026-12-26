import React from "react";

// What each state says, with the signer's name first. None of them says a
// notice is genuine or official: a signature only shows who signed a file and
// whether it changed afterwards.
const SIGNED = {
  verified: (name) => `Signed by ${name} · not changed since`,
  unlisted: (name) => `Signed by ${name} · signer not on this site's list`,
  updated: (name) => `Signed by ${name} · something allowed was added later`,
  changed: (name) => `Changed after ${name} signed it`,
  untrusted: (name) => `Signed by ${name} · certificate not recognised`,
  expired: (name) => `Signed by ${name} · certificate has expired`,
  revoked: (name) => `Signed by ${name} · certificate was cancelled`,
  unchecked: (name) => `Signed by ${name} · couldn't check if the certificate was cancelled`,
};

const UNSIGNED = {
  stamp: 'No digital signature. The "Digitally signed by" text alone proves nothing',
  scan: "Scanned copy · the signature can't be checked",
  damaged: "Couldn't check this signature",
};

const WARNINGS = new Set(["changed", "revoked", "untrusted", "stamp", "damaged"]);

export function signatureText({ state, signer }) {
  if (state === "damaged") return UNSIGNED.damaged;
  return SIGNED[state]?.(signer || "an unnamed signer") ?? UNSIGNED[state] ?? null;
}

// `unlisted` says it already. Every other state has to say it too.
const unlistedNote = ({ state, listed }, note) =>
  listed === false && state !== "unlisted" ? note : null;

const date = (iso) =>
  new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

function detail(item) {
  const when =
    item.signedAt &&
    (item.timeSource === "timestamp"
      ? `Signed on ${date(item.signedAt)}`
      : `First checked on ${date(item.signedAt)}`);
  const note = unlistedNote(item, "not on this site's list");
  return [signatureText(item), item.organization, note, when].filter(Boolean).join(" · ");
}

/** The `signature` object of a document from the API, or nothing. */
export default function SignatureBadge({ signature }) {
  const title = signature && signatureText(signature);
  if (!title) return null;
  const who = signature.signatures?.length > 1 ? "a signer isn't" : "signer not";
  const note = unlistedNote(signature, `${who} on this site's list`);
  const text = note ? `${title} · ${note}` : title;
  const className = WARNINGS.has(signature.state)
    ? "ptk-signature ptk-signature-warning"
    : "ptk-signature";
  if (!signature.signatures?.length) return <p className={className}>{text}</p>;
  return (
    <details className={className}>
      <summary>{text}</summary>
      <ul>
        {signature.signatures.map((item, i) => (
          <li key={i}>{detail(item)}</li>
        ))}
      </ul>
    </details>
  );
}
