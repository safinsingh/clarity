"""Speech boundaries are determined before the language model ever sees the text."""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass

from .common import Problem

# The timing grid is fixed. In particular, the narrator cannot use silence between thoughts.
PAUSE = 0.52
MAX_THOUGHT = 19
SLIDE_MARGIN = 0.22
END = re.compile(r'[.!?]["”\')]*$')
FILLER = re.compile(
    r"^(?:uh+|um+|erm|hmm|mm|ah|so|and|but|the|a|an|it|to|that|you|we|is|I)[.,-]*$", re.IGNORECASE
)


@dataclass(frozen=True)
class Phrase:
    id: int
    start: float
    end: float
    original: str
    slide: int | None
    # True timing anchors allow very short fades without clipping adjacent speech.
    before: float
    after: float
    reason: str
    unclear: tuple[str, ...]
    heard: str = ""  # Unedited transcript for reviewers of a normalized working copy.
    prior_examples: tuple[str, ...] = ()

    @property
    def evidence(self):
        data = {"raw_transcript": self.heard} if self.heard else {}
        if self.prior_examples:
            data["earlier_verbatim_examples"] = self.prior_examples
        return data

    @property
    def seconds(self):
        return round(self.end - self.start, 3)

    @property
    def activities(self):
        """Protect the task if an earlier example disambiguated an object in this beat."""
        if not self.heard:
            return ()
        return tuple(
            m[0]
            for m in re.finditer(r"\b[A-Za-z]{3,}ing an? [a-zA-Z]{3,}\b", self.original, re.IGNORECASE)
            if m[0].lower() not in self.heard.lower()
        )

    def loses_activity(self, text):
        return any(
            not re.search(r"\b" + re.escape(name) + r"\b", text, re.IGNORECASE) for name in self.activities
        )

    def row(self):
        return {
            "id": self.id,
            "start": self.start,
            "end": self.end,
            "original": self.original,
            "slide": self.slide,
            "status": "protected" if self.reason else "kept",
            "reason": self.reason,
        }


def _split_long(group):
    while group and group[-1]["end"] - group[0]["start"] > MAX_THOUGHT:
        # Don't invent a gap in a continuous run of speech.
        candidates = []
        for k in range(2, len(group)):
            a, b = group[k - 1], group[k]
            length = a["end"] - group[0]["start"]
            if length > MAX_THOUGHT:
                break
            gap = b["start"] - a["end"]
            if length < 3.5 or gap < 0.12:
                continue
            score = gap + 0.3 * int(a["text"].endswith((",", ":", ";"))) - abs(length - 11) * 0.017
            candidates.append((score, k))
        if not candidates:
            break
        _, k = max(candidates)
        yield group[:k]
        group = group[k:]
    if group:
        yield group


def _groups(words, cuts):
    group = []
    for w in words:
        if group:
            a = group[-1]
            gap = round(w["start"] - a["end"], 4)
            boundary = (
                a.get("speaker_id") != w.get("speaker_id")
                or w["type"] != "word"
                or a["type"] != "word"
                or gap >= PAUSE
                or (gap >= 0.10 and END.search(a["text"]))
                or any(a["start"] < c["time"] <= w["start"] for c in cuts)
                or (
                    gap >= 0.36
                    and a["text"].endswith((",", ":", ";"))
                    and a["end"] - group[0]["start"] >= 6.8
                )
            )
            if boundary:
                yield from _split_long(group)
                group = []
        group.append(w)
    yield from _split_long(group)


def phrases(data, cuts, views, duration):
    words = [
        w
        for w in data["words"]
        if w.get("type") != "spacing"
        and w.get("text", "").strip()
        and w.get("start") is not None
        and w.get("end") is not None
        and w["start"] < duration
    ]
    if not words:
        raise Problem("No timed speech was found.")
    lead = Counter(w.get("speaker_id") for w in words if w["type"] == "word").most_common(1)
    if not lead:
        raise Problem("The recording contains no spoken words.")
    turns = list(_groups(words, cuts))
    out = []
    for i, group in enumerate(turns):
        first, last = group[0], group[-1]
        start, end = max(0.0, first["start"]), min(duration, last["end"])
        before = round(start - (turns[i - 1][-1]["end"] if i else 0), 4)
        after = round((turns[i + 1][0]["start"] if i + 1 < len(turns) else duration) - end, 4)
        text = " ".join(w["text"].strip() for w in group)
        slide = next((v["id"] for v in views if v["start"] <= start < v["stop"]), None)
        weak = [
            (w["text"], w.get("logprob") or 0)
            for w in group
            if not FILLER.match(w["text"]) and (w.get("logprob") or 0) < -0.30
        ]
        reason = ""
        if first["type"] != "word":
            reason = "event"
        elif first.get("speaker_id") != lead[0][0]:
            reason = "speaker"
        elif (
            before < 0
            or after < 0
            or any(a["end"] > b["start"] + 0.05 for a, b in itertools.pairwise(group))
        ):
            reason = "overlap"
        elif any(c["time"] - SLIDE_MARGIN < end and c["end"] + SLIDE_MARGIN > start for c in cuts):
            reason = "slide"
        elif len(group) < 6 or end - start < 2.3 or end - start > MAX_THOUGHT or len(text) > 650:
            reason = "fragment"
        elif any(score < -0.85 for _, score in weak) or len(weak) > 3:
            reason = "unclear"
        elif (before < 0.055 and i) or (after < 0.055 and i + 1 < len(turns)):
            reason = "tight"
        out.append(Phrase(i, start, end, text, slide, before, after, reason, tuple(w for w, _ in weak)))
    return out
