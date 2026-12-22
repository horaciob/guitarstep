"""Where to start the course if you already play: one skill per level, in course order, answered yes or no.
The first "no" is where you start. Nothing is marked as passed: it only moves the suggested next lesson (each
lesson still has its own check to skip it for real)."""
from __future__ import annotations

# the main levels a placement can skip, in course order (later levels are reached by playing)
LEVELS = ["n1", "n2", "n3", "n16", "n4", "n24", "n5", "n17", "n21", "n23", "n8", "n9"]


def start_from(answers: list[bool]) -> str | None:
    """The level to start at from the yes/no answers (None: from the very beginning)."""
    for lid, yes in zip(LEVELS, answers):
        if not yes:
            return None if lid == LEVELS[0] else lid
    return LEVELS[len(answers)] if len(answers) < len(LEVELS) else LEVELS[-1]


# "what do you play already?", in one answer: where each one starts
EXPERIENCE = {"new": None, "chords": "n2", "songs": "n16", "advanced": "n8"}

# how technical the texts are, by the course level you've reached: 1 plain words, 2 musicians' words, 3 the full terms
STAGE_FROM = {2: "n16", 3: "n8"}


def _reached(d: dict) -> int:
    """How far along the course you are (index of a level): where you started, or past the last level with at
    least half of its lessons done, so one skipped lesson doesn't hold you back."""
    levels, done = _levels(), set(d["lessons"])
    k = next((i for i, lv in enumerate(levels) if lv["id"] == d.get("start_level")), 0)
    for i, lv in enumerate(levels):
        own = [x["id"] for x in lv["lessons"] if not x.get("recap")]
        if own and 2 * len(done.intersection(own)) >= len(own):
            k = max(k, i + 1)
    return k


def _levels() -> list[dict]:
    from . import catalog

    return catalog.course()["levels"]


def stage(d: dict) -> int:
    """1, 2 or 3: your stage from the course alone (`wording` adds your own choice)."""
    ids, k = [lv["id"] for lv in _levels()], _reached(d)
    return max([1] + [n for n, lid in STAGE_FROM.items() if k >= ids.index(lid)])


def wording(d: dict) -> dict:
    """{stage: the one to show, auto, choice: yours or None, new: it went up and you haven't been told,
    ask: we don't know yet what you play}."""
    auto, choice = stage(d), d.get("wording")
    return dict(stage=choice or auto, auto=auto, choice=choice, new=choice is None and auto > d["wording_seen"],
                ask=not d["level_asked"] and not d["lessons"] and d.get("start_level") is None)


def next_lesson(done: set[str], start: str | None) -> dict | None:
    """The first lesson not done, from the level you start at (or earlier ones, once those are all done)."""
    from . import catalog

    levels = catalog.course()["levels"]
    k = next((i for i, lv in enumerate(levels) if lv["id"] == start), 0)
    order = levels[k:] + levels[:k]
    return next((x for lv in order for x in lv["lessons"] if x["id"] not in done), None)
