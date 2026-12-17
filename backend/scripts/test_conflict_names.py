"""Check that name variants of the same party are caught by the conflict screen.

Usage (from backend/):
    python -m scripts.test_conflict_names

No network, no LLM. Each pair below is one party written two ways; a score under
WEAK_MATCH would let a former client through as a silent CLEAR.
"""

from __future__ import annotations

from app.conflicts import STRONG_MATCH, similarity

SAME_PARTY = [
    ("Joe Smith", "Joseph Smith"),
    ("Ed Park", "Edward Park"),
    ("Jen Lee", "Jennifer Lee"),
    ("Larry Wu", "Lawrence Wu"),
    ("Charlie Ross", "Charles Ross"),
    ("Bob Chen", "Robert Chen"),
    ("Smith & Sons Ltd", "Smith and Sons Ltd"),
]
DIFFERENT = [("James Ivanov", "James Silva"), ("Joe Smith", "Joe Smithers Holdings")]


def main() -> None:
    for a, b in SAME_PARTY:
        assert similarity(a, b) >= STRONG_MATCH, f"{a!r} vs {b!r}: {similarity(a, b):.3f}"
    for a, b in DIFFERENT:
        assert similarity(a, b) < STRONG_MATCH, f"{a!r} vs {b!r}: {similarity(a, b):.3f}"
    print("ok — nickname and '&' variants match as the same party")


if __name__ == "__main__":
    main()
