"""Preserve the lecturer’s convention for questions and time to respond."""

import re

INTERACTION = re.compile(
    r"\b(?:can (?:you|everyone|folks) (?:see|hear)|any (?:other )?questions|"
    r"does (?:that|this) make sense|good question|raise your hand|your name|good job|"
    r"any guesses|anyone online|which means(?=\s*\?)|is that clear|questions so far|"
    r"(?:do|does) (?:you|anyone|anybody|someone) (?:know|remember|think|want)|"
    r"who (?:knows|wants)|(?:give|take) (?:you |us )?(?:a |one )?(?:second|minute|moment)|"
    r"(?:can|could|would) (?:someone|anyone|you|somebody) (?:tell|explain|guess|answer|predict|spot)|"
    r"what (?:do you think|would you (?:do|say|expect|guess))|"
    r"(?:please )?pause (?:here|now|for a (?:moment|second)|the (?:video|recording|lecture))|"
    r"(?:i['’]ll|i will|let['’]s) (?:wait|give you (?:a few|some|time))|"
    r"(?:stop|pause) and (?:think|try|predict)|(?:try to|go ahead and) (?:guess|predict|answer)|"
    r"(?:think (?:about (?:it|that|this)|it over)|work it out) (?:first|for a|on your own)|"
    r"(?:turn to|discuss (?:this|it) with) (?:a|your) (?:neighbor|partner)|"
    r"show of hands|shout (?:it|the answer) out|let me know (?:your|what you))\b",
    re.IGNORECASE,
)

# A question mark after a habitual tag isn't permission to add a question.
# “How do we make sure it works, right?” still contains a real question.
TAG = re.compile(r"(?:^|,\s*|\s+)(?:right|all right|okay|ok|yeah|you know)\s*$", re.IGNORECASE)
QUESTION = re.compile(
    r"^(?:(?:well|so|and|but|now|then|uh|um)[,\s]+)*"
    r"(?:(?:how|what|why|where|when|who|which)\s+)?"
    r"(?:would|will|can|could|should|do|did|does|is|are|was|were|has|have|may|might)\b",
    re.IGNORECASE,
)


def counts(text):
    """Count the available direct questions and filler tags separately."""
    direct = tags = 0
    for match in re.finditer(r"([^.!?]*)\?", text):
        sentence = match[1].strip()
        if TAG.search(sentence) and not QUESTION.match(sentence):
            tags += 1
        else:
            direct += 1
    return direct, tags


def changes_address(original, candidate):
    if INTERACTION.search(original) or INTERACTION.search(candidate):
        return True
    before, old_tags = counts(original)
    after, new_tags = counts(candidate)
    return after > before or new_tags > old_tags
