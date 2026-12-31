"""Index main-speaker timing for pronunciation and local playback."""

from __future__ import annotations

import re
from collections import Counter, defaultdict


def examples(speech):
    words = [
        w
        for w in speech.get("words", [])
        if w["type"] == "word" and w.get("end") is not None and w.get("start") is not None
    ]
    index = defaultdict(list)
    if not words:
        return {}
    lead = Counter(w.get("speaker_id") for w in words).most_common(1)[0][0]
    for w in words:
        if w.get("speaker_id") != lead:
            continue
        token = w["text"].strip(" \t.,?!:;\"'()").removesuffix("'s").removesuffix("’s")
        if 0.11 <= w["end"] - w["start"] <= 1.65 and re.fullmatch(r"[A-Za-z][A-Za-z0-9/-]{1,26}", token):
            index[token].append((w["start"], w["end"]))
    return index
