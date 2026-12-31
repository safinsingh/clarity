"""Track spoken qualifications independently of the model's content outline."""

from __future__ import annotations

import re

# Allow natural equivalents and the collapse of repeated restarts. This check
# catches omissions. Attachment, scope and logical equivalence still need review.
STANCE = r"i (?:think|believe|guess|suspect|expect|assume|imagine|suppose|feel)"
CAUTION = r"maybe|perhaps|possibly|potentially|might|may"
APPROX = r"roughly|approximately|about (?=\d)|around (?=\d)"
RULES = tuple(
    (re.compile(rf"\b(?:{src})\b", re.IGNORECASE), re.compile(rf"\b(?:{dst})\b", re.IGNORECASE))
    for src, dst in [
        (
            STANCE,
            rf"{STANCE}|i(?:['’]d| would) (?:describe|say|call)|in my (?:view|opinion)|it seems to me",
        ),
        (CAUTION, rf"{CAUTION}|could|possible|possibility|there['’]s a chance"),
        (r"probably|likely", r"probably|likely|in all likelihood"),
        (APPROX, APPROX),
        (r"always", r"always|every time|in every case|at all times|in all (?:cases|these scenarios)"),
        (r"only if", r"only if|only when|requires?"),
        (r"at most", r"at most|no more than|at the most"),
        (r"at least(?! (?:I|we)\b)", r"at least|no (?:less|fewer) than|at a minimum"),
    ]
)


def missing(original: str, reading: str) -> list[str]:
    """Return actual source markers for a repair, regardless of the first model's notes."""
    return [
        marker.group()
        for source, equivalent in RULES
        if (marker := source.search(original)) and not equivalent.search(reading)
    ]
