// The demo reads notices from the Django app in backend/ when it's running
// (`npm run dev` forwards /api to it). Without it, it falls back to the
// made-up notices and forms in samples/, without search.

export async function loadNotices() {
  try {
    const response = await fetch("/api/pdf/documents/");
    const type = response.headers.get("Content-Type") || "";
    if (response.ok && type.includes("application/json")) {
      const data = await response.json();
      return { notices: data.results, searchable: true };
    }
  } catch {
    // Backend not running; use the samples.
  }

  const base = import.meta.env.BASE_URL;
  const samples = await (await fetch(`${base}index.json`)).json();
  const notices = samples.map((sample) => ({
    id: sample.id,
    title: sample.title,
    uploadedAt: sample.date,
    pageCount: sample.pageCount,
    fileUrl: `${base}${sample.file}`,
    // The sample forms are opened fillable; the notices aren't forms.
    fillable: Boolean(sample.fillable),
  }));
  return { notices, searchable: false };
}

export async function searchNotices(query, { from = "", to = "", all = false } = {}) {
  const params = new URLSearchParams({ q: query });
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  if (all) params.set("all", "1");
  const response = await fetch(`/api/pdf/search/?${params}`);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.error || `Search failed (${response.status})`);
  }
  const { results, tableRows = [], replacedMatches = 0 } = await response.json();
  return { pages: results, tableRows, replacedMatches };
}

export async function loadVersions(id, signal) {
  const response = await fetch(`/api/pdf/documents/${id}/`, { signal });
  const { replacedBy = null, replaces = [] } = response.ok ? await response.json() : {};
  return { replacedBy, replaces };
}

export async function loadTables(id, signal) {
  const response = await fetch(`/api/pdf/documents/${id}/tables/`, { signal });
  return response.ok ? (await response.json()).results : [];
}

export function noticeHash(notice, page) {
  return `#${new URLSearchParams({ notice: notice.id, page })}`;
}

export async function readNoticeHash(hash, notices, searchable, signal) {
  const params = new URLSearchParams(hash.slice(1));
  const id = params.get("notice");
  let notice = notices.find((item) => String(item.id) === id);
  // The backend lists only the latest notices, but search can find older ones.
  if (!notice && searchable && id && /^[1-9]\d*$/.test(id)) {
    try {
      const response = await fetch(`/api/pdf/documents/${id}/`, { signal });
      if (response.ok) notice = await response.json();
    } catch {
      // An unavailable notice falls back to the first one in the demo.
    }
  }
  if (!notice) return notices[0] ? { notice: notices[0], page: 1 } : null;

  const requested = Number(params.get("page"));
  const page =
    Number.isSafeInteger(requested) && requested > 0
      ? Math.min(requested, notice.pageCount || 1)
      : 1;
  return { notice, page };
}
