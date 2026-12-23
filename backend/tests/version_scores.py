"""Score duplicate and revision detection on the notices in tests/versions/.

Used by test_version_accuracy.py and scripts/score_versions.py. Every pair of
notices is judged, as if each could meet every other, and counts as linked
only if the shortlist would have found it.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

from pdf_toolkit import versions

FOLDER = Path(__file__).resolve().parent / "versions"
# These are copies of the notice they're `of`, not a new version of it.
COPIES = {"same-file", "export", "scan"}


@dataclass
class Pair:
    a: dict
    b: dict
    truth: str  # "duplicate", "revision" or "" for different notices
    alike: float
    shortlisted: bool

    @property
    def scan(self):
        return "scan" in (self.a["kind"], self.b["kind"])

    def verdict(self, threshold):
        if not self.shortlisted:
            return versions.Verdict()
        return versions.judge(self.a["notice"], self.b["notice"], threshold)

    def right_way(self, verdict):
        """For a revision, the notice that would be hidden is the older one."""
        older = self.a if verdict.newer is self.b["notice"] else self.b
        newer = self.b if older is self.a else self.a
        return self.truth != "revision" or older["version"] < newer["version"]


def load():
    """The manifest's entries, each with its Notice, which notice it's a copy
    or revision of, and which version of that one it is."""
    texts = json.loads((FOLDER / "texts.json").read_text(encoding="utf-8"))
    entries = json.loads((FOLDER / "manifest.json").read_text(encoding="utf-8"))
    by_id = {}
    for pk, entry in enumerate(entries, start=1):
        pages = texts[entry["file"]]
        data = (FOLDER / "pdfs" / entry["file"]).read_bytes()
        entry["pages"] = pages
        entry["notice"] = versions.Notice(
            title=entry["title"],
            text="\n".join(page["text"] for page in pages),
            uploaded_at=datetime.fromisoformat(entry["uploaded"]).replace(tzinfo=timezone.utc),
            file_sha256=hashlib.sha256(data).hexdigest(),
            incomplete=any(page["source"] == "missing" for page in pages),
            ocr=any(page["source"] == "ocr" for page in pages),
            pk=pk,
        )
        signature = versions.signature(entry["notice"])
        entry["bands"] = set(versions.band_keys(signature))
        of = by_id.get(entry["of"])
        entry["root"] = of["root"] if of else entry["id"]
        entry["version"] = 0 if not of else of["version"] + (entry["kind"] not in COPIES)
        by_id[entry["id"]] = entry
    return entries


def pairs(entries):
    result = []
    for a, b in combinations(entries, 2):
        truth = ""
        if a["root"] == b["root"]:
            truth = "duplicate" if a["version"] == b["version"] else "revision"
        x, y = a["notice"], b["notice"]
        exact = x.file_sha256 == y.file_sha256 or (x.comparable and x.text_sha256 == y.text_sha256)
        found = exact or bool(a["bands"] & b["bands"])
        result.append(Pair(a, b, truth, versions.similarity(x, y), found))
    return result


@dataclass
class Score:
    right: int = 0
    linked: int = 0
    true: int = 0
    shortlisted: int = 0

    @property
    def precision(self):
        return self.right / self.linked if self.linked else 1.0

    @property
    def recall(self):
        return self.right / self.true if self.true else 1.0


def score(found, kind, threshold=versions.SIMILAR):
    """Precision and recall for one kind of link."""
    result = Score()
    for pair in found:
        verdict = pair.verdict(threshold)
        result.true += pair.truth == kind
        result.shortlisted += pair.truth == kind and pair.shortlisted
        result.linked += verdict.kind == kind
        result.right += verdict.kind == kind == pair.truth and pair.right_way(verdict)
    return result


def wrongly_hidden(found, threshold=versions.SIMILAR):
    """Pairs where a notice that is still valid would be hidden."""
    wrong = []
    for pair in found:
        verdict = pair.verdict(threshold)
        if verdict.kind and (not pair.truth or not pair.right_way(verdict)):
            wrong.append((pair.a["id"], pair.b["id"], verdict.reason))
    return wrong


def to_check(found, threshold=versions.SIMILAR):
    return [pair for pair in found if pair.verdict(threshold).possible]
