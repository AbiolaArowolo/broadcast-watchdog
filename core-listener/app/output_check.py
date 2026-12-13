# File:         output_check.py
# Purpose:      The output settings check (the unpublished design notes, his choice of 2026-12-08). A playout can run and advance and still send nothing usable down the SDI cable
#               when its DeckLink output is switched off, points at the wrong card or has the wrong format. Each sender reports the settings Insta saved (facts only); this file holds
#               the agreed assignment and turns a reported block into plain lines for the tile. Changing what counts as correct never means touching a playout PC.
# Inputs:       An endpoint id, the output block its sender reported (or None), and the blocks of the other channels on the same PC (for the clash).
# Outputs:      {"state": "ok" | "wrong" | "unreadable" | "none", "lines": [...]}. Only "ok" and "wrong" are judgements; "unreadable" and "none" are unknown and main.py
#               keeps the last judgement while they last, so unknown is never shown as wrong and never produces a "fixed" event.
# Dependencies: words.py (a count and its noun agree). No database, network or clock: main.py feeds it and acts on what it says (the same shape as maintenance.py).
from typing import Optional

from app import words

# The agreed assignment, from his DeckLink Output screenshots of 2026-12-08. The video mode was confirmed against the encoders the same day (the chain after MAIN runs at a
# true 30.000 fps, so 1080i60), and he said yes to judging it. ops/test_output_check.py checks this table against the one in the spec, so the two cannot drift apart.
# "name" is how the clash sentence names the channel.
EXPECTED = {
    "MAIN-USA": {"name": "USA", "enabled": True, "device": "DeckLink Mini Monitor", "connection": "SDI", "pixel_format": "8-bit YUV 4:2:2",
                 "embedded_audio": True, "audio_channels": 2, "video_mode": "1080i60"},
    "MAIN-Caribbean": {"name": "Caribbean", "enabled": True, "device": "DeckLink Duo (1)", "connection": "SDI", "pixel_format": "8-bit YUV 4:2:2",
                       "embedded_audio": True, "audio_channels": 2, "video_mode": "1080i60"},
    "SITE-B": {"name": "SITE-B", "enabled": True, "device": "DeckLink Mini Monitor", "connection": "SDI", "pixel_format": "8-bit YUV 4:2:2",
                "embedded_audio": True, "audio_channels": 2, "video_mode": "720p59.94"},
}
# The order channels are named in a clash sentence, so both tiles say it the same way ("USA and Caribbean").
_NAME_ORDER = [row["name"] for row in EXPECTED.values()]
# The text fields compared as words, in the order their lines appear, with the label each line uses.
_TEXT_FIELDS = (("device", "device"), ("connection", "connection"), ("video_mode", "video mode"), ("pixel_format", "pixel format"))

NOT_FOUND = "Output settings not found"
NOT_READABLE = "Output settings not readable"


def _text(value) -> Optional[str]:
    """A non-empty string, or None (unknown). Anything else the sender might send is unknown, never a value."""
    return value if isinstance(value, str) and value else None


def _count(value) -> Optional[int]:
    """A whole number, or None. bool is excluded on purpose: in Python True is an int, and True channels is not a count."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _phrase(label: str, value: str) -> str:
    """'connection' + 'HDMI' -> 'connection HDMI'. The sender sends an unknown number as 'connection 4', 'format 3' or 'mode 7'; that already carries the last word of the
    label, so it is not said twice: 'connection 4', 'pixel format 3', 'video mode 7'."""
    last = label.split()[-1]
    if value.lower().startswith(last + " "):
        return label[: len(label) - len(last)] + value
    return f"{label} {value}"


def _own_lines(block: dict, expected: dict) -> list:
    lines = []
    if block.get("enabled") is False:                     # `is`, not truthiness: only a real false is "off"; 0 or "false" is unknown
        lines.append("Output: DeckLink output is switched off")
    for field, label in _TEXT_FIELDS:
        actual = _text(block.get(field))
        if actual is not None and actual != expected[field]:
            lines.append(f"Output: {_phrase(label, actual)}, expected {expected[field]}")
    if block.get("embedded_audio") is False:
        lines.append("Output: embedded audio is off, expected on")
    channels = _count(block.get("audio_channels"))
    if channels is not None and channels != expected["audio_channels"]:
        lines.append(f"Output: {words.plural(channels, 'audio channel')}, expected {expected['audio_channels']}")
    return lines


def _clash_lines(own_name: str, block: dict, siblings) -> list:
    """Two channels of one PC set to the same card. Only when both devices are known: an unknown side never makes a clash."""
    device = _text(block.get("device"))
    if device is None:
        return []
    lines = []
    for other_name, other in siblings or ():
        if not isinstance(other, dict) or other.get("status") != "ok" or _text(other.get("device")) != device:
            continue
        first, second = sorted((own_name, other_name), key=lambda name: _NAME_ORDER.index(name) if name in _NAME_ORDER else len(_NAME_ORDER))
        lines.append(f"Output: {first} and {second} are both set to {device}")
    return lines


def judge(endpoint_id: str, block, siblings=()) -> dict:
    """The tile's output check for one playout. `siblings` is a list of (channel name, block) for the other channels on the same PC."""
    expected = EXPECTED.get(endpoint_id)
    if expected is None or not isinstance(block, dict):
        return {"state": "none", "lines": []}              # no agreed row, or an older sender that sends no block: no line and no event
    status = block.get("status")
    if status == "missing":
        return {"state": "unreadable", "lines": [NOT_FOUND]}
    if status != "ok":
        return {"state": "unreadable", "lines": [NOT_READABLE]}
    lines = _own_lines(block, expected) + _clash_lines(expected["name"], block, siblings)   # the clash only adds: it never hides a player's own lines
    return {"state": "wrong" if lines else "ok", "lines": lines}


ESCALATE_AFTER_SECONDS = 300           # his rule of 2026-12-08: "after 5 minutes if no changes change to red and the alarm and email"
ROOT_CAUSE = "Output Setting Wrong"


def escalation(check, clock, now) -> Optional[dict]:
    """The red alarm for a difference nobody fixed in 5 minutes, or None.

    `clock` is main.py's stored record for a playout whose last JUDGEMENT is wrong: {"since": aware datetime it first went wrong, "lines": its stored lines}, or None.
    A different wrong setting does not restart the count (main.py keeps "since"), and an unknown reading is not a fix: only a reading judged "ok" ends it. The
    returned status is an ordinary critical one, so the existing paths act on it: red tile and banner, the siren, and one critical e-mail. It clears by itself
    when the settings are fixed (his choice), because the next pass judges "ok" and this returns None; main.py never holds it."""
    if not clock or not isinstance(check, dict) or check.get("state") == "ok" or clock.get("since") is None:
        return None
    waited = (now - clock["since"]).total_seconds()
    if waited < ESCALATE_AFTER_SECONDS:
        return None
    # The current lines when the reading is a judgement; the stored ones when it is unknown (the difference was never seen fixed).
    lines = check.get("lines") if check.get("state") == "wrong" and check.get("lines") else (clock.get("lines") or [])
    said = "; ".join(line[len("Output: "):] if line.startswith("Output: ") else line for line in lines)
    return {"level": "critical", "label": "Critical Alarm", "root_cause": ROOT_CAUSE, "email_eligible": True,
            "detail": f"Output settings still wrong after {words.plural(int(waited // 60), 'minute')}: {said}"}


def diagnostics_value(check: dict) -> str:
    """The value of the Output row in the tile's details."""
    if check["state"] == "none":
        return "not reported"
    if check["state"] == "ok":
        return "as agreed"
    return "; ".join(check["lines"])
