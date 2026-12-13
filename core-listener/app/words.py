# File:         words.py
# Purpose:      One place for the small grammar rules the monitor's own sentences need, so a count and its noun always agree ("1 push", "2 pushes", "0 pushes"). The owner
#               pointed out on 2026-11-18 that "1 of 1 pushes connected" is wrong English; every sentence built from a number goes through here instead of adding its own "s".
# Inputs:       A count (an int, or a float), the singular noun, and (only for an irregular plural) the plural noun.
# Outputs:      Plain strings.
# Dependencies: None. The dashboard's script carries the same rule as uiPlural (dashboard.py); ops/test_words.py runs both and checks that they give the same answers.


def _regular_plural(singular: str) -> str:
    """push -> pushes, match -> matches, box -> boxes, entry -> entries, stream -> streams. Enough for the nouns this monitor uses; an irregular one is passed in by the caller."""
    if singular.endswith(("s", "x", "z", "ch", "sh")):
        return singular + "es"
    if len(singular) > 1 and singular.endswith("y") and singular[-2] not in "aeiou":
        return singular[:-1] + "ies"
    return singular + "s"


def noun(count, singular: str, many: str = "") -> str:
    """The noun that agrees with `count`: exactly 1 takes the singular; everything else (0, 2, 1.5) takes the plural."""
    return singular if count == 1 else (many or _regular_plural(singular))


def plural(count, singular: str, many: str = "") -> str:
    """The count and its noun together: plural(1, "push") is "1 push", plural(8, "push") is "8 pushes", plural(0, "second") is "0 seconds"."""
    shown = int(count) if isinstance(count, float) and count == int(count) else count
    return f"{shown} {noun(count, singular, many)}"
