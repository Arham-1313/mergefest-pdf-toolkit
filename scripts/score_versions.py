"""Show how other thresholds would do on the notices in backend/tests/versions/.

    cd backend && python ../scripts/score_versions.py

The threshold is chosen on the families marked "tune" in manifest.json; the
others show whether it holds for notices it wasn't chosen on.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")

import django  # noqa: E402

django.setup()

from tests import version_scores as scores  # noqa: E402


def main():
    entries = scores.load()
    for tune, name in ((True, "Families used to choose"), (False, "Held-out families")):
        found = scores.pairs([entry for entry in entries if entry["tune"] == tune])
        print(f"\n{name}\n")
        print(
            "| Threshold | Wrongly hidden | Dup. precision | Dup. recall | Rev. precision "
            "| Rev. recall | To check |"
        )
        print("|" + " --- |" * 7)
        for threshold in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95):
            duplicate = scores.score(found, "duplicate", threshold)
            revision = scores.score(found, "revision", threshold)
            print(
                f"| {threshold} | {len(scores.wrongly_hidden(found, threshold))} "
                f"| {duplicate.precision:.2f} | {duplicate.recall:.2f} "
                f"| {revision.precision:.2f} | {revision.recall:.2f} "
                f"| {len(scores.to_check(found, threshold))} |"
            )


if __name__ == "__main__":
    main()
