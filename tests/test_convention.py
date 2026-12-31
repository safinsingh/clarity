"""A change of delivery must never introduce a wait for the listener."""

from dataclasses import replace

import pytest

from clarity import editor, interaction, scenes, windows


@pytest.mark.parametrize(
    "attempt",
    [
        "Take a moment to work it out.",
        "Pause here and decide which value you expect.",
        "Pause the video and try to predict the value.",
        "I’ll give you a few seconds to think.",
        "Let's wait for your answer.",
        "Could someone explain the difference?",
        "Turn to your neighbor and discuss the answer.",
        "Work it out on your own.",
        "Go ahead and guess the next value.",
    ],
)
def test_declared_or_implied_wait_is_rejected_with_or_without_question_marks(thought, attempt):
    assert editor.final_guard(thought, attempt) == "interaction"
    assert scenes.guard(thought, attempt, "?" in attempt, "wright") == "interaction"
    # An actual invitation stays in the speaker's voice.
    invitation = replace(thought, original=attempt)
    assert not windows.permits([invitation], 0)
    assert editor.final_guard(invitation, "Here is the next value.") == "interaction"


@pytest.mark.parametrize("tag", ["right", "okay", "yeah", "all right", "you know"])
def test_habitual_tag_never_licenses_a_new_question(thought, tag):
    r = replace(thought, original=f"When we look at the die, there's SRAM, {tag}?")
    made_up = "Where is the SRAM?"
    # Even an erroneous planner classification must not overrule the text.
    assert scenes.guard(r, made_up, True, "wright") == "interaction"
    assert editor.final_guard(r, made_up) == "interaction"
    assert not scenes.guard(r, "The die contains SRAM.", False, "wright")
    assert not editor.final_guard(r, f"The die contains SRAM, {tag}?")


def test_actual_rhetorical_question_can_continue_immediately(thought):
    r = replace(thought, original="So how do we guarantee it gets current data, right? This matters.")
    line = "How do we guarantee the reader sees current data? This matters."
    assert interaction.counts(r.original) == (1, 0)
    assert not scenes.guard(r, line, True, "wright")
    assert not editor.final_guard(r, line)
    assert interaction.changes_address(r.original, "What does it read? Any guesses?")
    assert interaction.changes_address(r.original, "How do we tell? Why does that matter?")


def test_reporting_and_thinking_are_not_instructions_to_the_listener():
    assert not interaction.changes_address(
        "We need to consider how the two cases differ.", "We have to think about the two cases."
    )
    assert not interaction.changes_address("The core has to wait.", "The CPU waits for a response.")


@pytest.mark.parametrize(
    "original,loses,keeps",
    [
        (
            "I think the core gets attention.",
            "The core gets attention.",
            "In my view, the core gets attention.",
        ),
        ("We might use a bus.", "We use a bus.", "We could use a bus."),
        ("At most four fit.", "Four fit.", "No more than four fit."),
        ("It always waits.", "It waits.", "It waits every time."),
        ("Only if valid.", "When valid.", "Only when valid."),
        ("Roughly 4 percent.", "4 percent.", "About 4 percent."),
    ],
)
def test_preserve_strength_without_word_for_word_copying(original, loses, keeps):
    from clarity import qualifications

    assert qualifications.missing(original, loses)
    assert not qualifications.missing(original, keeps)


@pytest.mark.parametrize("outcome", ["omitted", "dropped", "unreviewed", "reviewed", "question"])
def test_missing_stance_needs_repair_and_fresh_review(tmp_path, thought, monkeypatch, outcome):
    from clarity.pipeline import Settings

    row = replace(thought, original="I think the core gets the most attention.")
    data = {"beats": [{"id": 0, "speech": row.original, "target_words": 10}]}
    results = {
        0: {"status": "approved", "reason": "scene", "text": "The core receives the most attention."}
    }

    def repair(folder, model, instructions, request, *args, **kw):
        assert request["beats"][0]["markers"] == ["I think"]
        if outcome == "omitted":
            return {"beats": []}
        text = {
            "dropped": "The most attention goes to the core.",
            "question": "I think the core receives most attention. Right?",
        }.get(outcome, "I think most attention goes to the core.")
        return {"beats": [{"id": 0, "text": text}]}

    monkeypatch.setattr(scenes, "complete", repair)

    def check(folder, material, choices):
        assert choices == {0: "I think most attention goes to the core."}
        return {0: {"decision": "accept"}} if outcome == "reviewed" else {}

    monkeypatch.setattr(scenes, "review", check)
    scenes.check_qualifications(tmp_path, Settings(depth=95), [row], data, results)
    if outcome == "reviewed":
        assert results[0]["text"].startswith("I think")
    else:
        assert results[0] == {"status": "protected", "reason": "meaning"}
