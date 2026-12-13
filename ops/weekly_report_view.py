# File:         weekly_report_view.py
# Purpose:      Draws the weekly report from the data weekly_report.py builds: (1) render_email: the SHORT mail an executive reads in a minute; (2) render_html: the FULL report, attached to the mail
#               as a web page whose long sections fold away; (3) summary_text: the short plain-text twin of the mail. A mail app cannot fold a section (Gmail and Outlook drop that), a browser can,
#               which is why the long part is an attachment and not part of the mail.
# Inputs:       The report dict from weekly_report.build_report(). Nothing else, and no network, no clock, no file.
# Outputs:      Strings of HTML or text. No script runs in the mail; the attachment holds two tiny buttons' worth of script and works without it.
# Dependencies: Python standard library and weekly_report.py (the data, the wording helpers and the section rules this file only draws). Core's Python has no imaging library, so every
#               chart is made of table cells: it draws in every mail app and in a browser, prints, and needs no picture to travel with the mail.
"""Why it looks like this (research notes, 2026-11-16). What executives are told to expect of a status report, from the sources the owner's deep-research request turned up: lead with
ONE headline and its meaning in a sentence; show exceptions and trends, not every number; explain why a figure moved instead of leaving the reader to; keep every number traceable to the
record (the full report is that record); a traffic light must be backed by a number; never rely on colour alone. Mail apps cannot fold sections (Apple Mail does; Gmail and Outlook do not),
so the mail is short on purpose and the folding report travels as an attachment. A web page can also be printed or saved as a PDF from the browser, which is how it reaches a board pack.
"""
from html import escape as _esc
from typing import Optional

from weekly_report import (
    CAUSE_GROUPS, LOGO_CID, MAX_BARS_PER_PERSON, MAX_FAILURE_LINES, MAX_INCIDENT_LINES, MAX_RED_LINES, MAX_SHIFT_LINES, PLAYOUTS, RESPONSE_INTRO,
    _ack_text, _done_text, _on_shift_text, _person_response_text, _plain, _plural, _response_notes, _shift_end, _stops_of, _when,
    fmt_duration, fmt_uptime, group_label, known_time, label_of, local_day, local_time, zone_label,
)

DASHBOARD_URL = "https://watchdog.corp.example/"

# An official, printable sheet: a white page on a quiet grey, one navy band, red only for a critical incident. Every text colour passes 4.5:1 on its background.
_BG = "#e9edf3"
_SHEET = "#ffffff"
_CARD = "#ffffff"          # the gap between two bar segments is drawn in the card's own colour
_SOFT = "#f3f5f9"          # a quiet band: table heads, notes
_LINE = "#d3dae5"
_TEXT = "#0f1b2d"
_TEXT2 = "#2c3b52"
_MUTED = "#57667d"
_NAVY = "#0b2545"
_ACCENT = "#1f4e8c"
_GREEN = "#1b7f3a"
_ORANGE = "#b54708"
_RED = "#c0262d"
_ON_NAVY = "#dbe6f5"       # the lighter text on the navy band
_CELL_QUIET = "#dff0e4"    # an hour with no incident
_CELL_UNKNOWN = "#e6e9ef"  # an hour outside the week, or before the staff records begin: not known, and not drawn as either state
_SHIFT_LOW = "#dbe4f0"     # the shift row's palest tint (a sliver of the hour covered); the full tint is _ACCENT

# One colour per playout in every chart (the dataviz set, checked against a white card; none is red because red means an alarm in this report).
PLAYOUT_COLORS = {"SITE-A": "#2f6fd0", "SITE-B": "#d95926", "MAIN - USA": "#12805a", "MAIN - Caribbean": "#a86f00", "BACKUP - USA": "#c23d73", "BACKUP - Caribbean": "#00693a"}
OTHER_LABEL = "Not identified"            # reds whose player could not be told: grey, and only drawn when there are some
OTHER_COLOR = "#64748b"
COLUMN_TALLEST_PX = 150                   # the tallest day column
COLUMN_MAX_PX_PER_RED = 24                # a quiet week must not draw giant blocks
COLUMN_MIN_SEGMENT_PX = 3                 # one red is always visible
SEGMENT_GAP_PX = 2
HOURS_COLOR = "#7f93b0"                   # hours on shift: a neutral steel blue, because hours are not a playout and must not borrow a playout's colour
EMAIL_CAUSE_ROWS = 7                      # the mail lists at most this many cause groups (there are only seven)
EMAIL_PEOPLE_ROWS = 10                    # and at most this many people (the Staff page allows ten)


# ---- Section fragments kept from the first design (their wording and edge cases are unchanged; only the palette is new) ----------------------------------------
def _percent(count: int, total: int) -> str:
    return f"{round(100 * count / total)}%" if total else "0%"


def column_px_per_red(tallest_total: int) -> float:
    """Pixels per red alarm so the tallest column is COLUMN_TALLEST_PX high, but never more than COLUMN_MAX_PX_PER_RED (a quiet week draws small, honest columns)."""
    return COLUMN_MAX_PX_PER_RED if tallest_total <= 0 else min(COLUMN_MAX_PX_PER_RED, COLUMN_TALLEST_PX / tallest_total)


def stack_segments(counts: dict, per_red: float) -> list:
    """[(key, count, height in px)] from the bottom of a stacked column up, in the order of `counts`, skipping zeros. Heights are proportional to the count; a segment is never
    thinner than COLUMN_MIN_SEGMENT_PX so one red is always seen (only a day with over fifty reds is affected by that floor)."""
    return [(key, count, max(COLUMN_MIN_SEGMENT_PX, int(count * per_red + 0.5))) for key, count in counts.items() if count > 0]


def person_chart_rows(shifts: dict) -> list:
    """What the per-person chart draws, in the same name order as the counts (never sorted by anything else): the hours on shift as a share of the longest total, and the reds that
    began during the person's shifts as shares of the largest count, split by playout. Each bar has its OWN scale, so hours and reds are never drawn against one axis."""
    people = shifts["people"]
    top_seconds = max((person["seconds"] for person in people), default=0)
    top_reds = max((person["reds"] for person in people), default=0)
    return [{"name": person["name"], "seconds": person["seconds"], "hours_pct": 100 * person["seconds"] / top_seconds if top_seconds else 0.0, "reds": person["reds"],
             "segments": [(playout, count, 100 * count / top_reds) for playout, count in person["by_playout"].items()]} for person in people]


def _bars(rows: list, color: str, empty: str, keep_rows: bool = False) -> str:
    """Email-safe bar chart: table-cell widths as percentages, no images, renders in every client. rows = [(label, count)] or [(label, count, own colour)].
    keep_rows: with nothing to draw, still list every row at zero (the six playouts are a fixed set, so a quiet one is a row at zero, not a missing row)."""
    top = max([row[1] for row in rows], default=0)
    if not top and not keep_rows:
        return f'<div style="color:{_GREEN};font-size:13px;">{empty}</div>'
    out = ""
    for row in rows:
        label, count = row[0], row[1]
        bar = row[2] if len(row) > 2 else color
        pct = max(4, round(count / top * 100)) if count else 0
        out += f"""
        <tr>
          <td style="padding:5px 8px 5px 0;color:{_TEXT2};font-size:12.5px;width:34%;">{label}</td>
          <td style="padding:5px 0;"><table cellpadding="0" cellspacing="0" style="width:100%;"><tr>
            <td style="background:{bar if count else _LINE};border-radius:6px;height:10px;width:{pct or 1}%;"></td><td style="width:{100 - (pct or 1)}%;"></td></tr></table></td>
          <td style="padding:5px 0 5px 10px;color:{_TEXT};font-size:12.5px;font-weight:700;text-align:right;width:26px;">{count}</td>
        </tr>"""
    note = f'<div style="color:{_GREEN};font-size:13px;margin-top:6px;">{empty}</div>' if not top else ""
    return f'<table style="width:100%;border-collapse:collapse;">{out}</table>{note}'


def staff_html(duty) -> str:
    """The People on duty panel. Every name is escaped: a name is typed by a person, unlike everything else in this report."""
    def note(text: str) -> str:
        return f'<div style="color:{_MUTED};font-size:13px;">{_esc(text)}</div>'

    def fact(label: str, value: str) -> str:
        return (f'<tr><td style="padding:6px 10px 6px 0;color:{_MUTED};font-size:12.5px;vertical-align:top;width:34%;">{_esc(label)}</td>'
                f'<td style="padding:6px 0;color:{_TEXT2};font-size:13px;">{_esc(value)}</td></tr>')

    if duty is None:
        return note("The staff records could not be read when this report was made.")
    parts = []
    if not duty["shifts"]:
        parts.append(note("No one started a shift this week."))
    else:
        facts = fact("On duty now", ", ".join(duty["on_now"]) or "nobody") + fact("Most at the same time", str(duty["peak"]))
        facts += "".join(fact(p["name"], f"{_plural(p['shifts'], 'shift')}, {fmt_duration(p['seconds'])}") for p in duty["people"])
        shifts = "".join(f'<tr><td style="padding:6px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:12.5px;"><b style="color:{_TEXT};">{_esc(s["name"])}</b> '
                         f'<span style="color:{_MUTED};">{_esc(_when(s["start"]))} to {_esc(_shift_end(s))}</span></td></tr>' for s in duty["shifts"][:MAX_SHIFT_LINES])
        more = len(duty["shifts"]) - MAX_SHIFT_LINES
        parts.append(f'<table style="width:100%;border-collapse:collapse;">{facts}</table><div style="height:10px;"></div><table style="width:100%;border-collapse:collapse;">{shifts}</table>'
                     + (note(f"...and {_plural(more, 'more shift')}") if more > 0 else ""))
    if duty["unended"]:
        parts.append(note("Started and never ended (over 48 hours): " + "; ".join(f"{u['name']}, since {_when(u['start'])}" for u in duty["unended"])))
    if duty["unreadable"]:
        parts.append(note(f"{_plural(duty['unreadable'], 'staff record')} could not be read and {'was' if duty['unreadable'] == 1 else 'were'} left out."))
    return "".join(parts)


def _html_note(text: str, color: str = _MUTED) -> str:
    return f'<div style="color:{color};font-size:12.5px;line-height:1.5;margin-bottom:8px;">{_esc(text)}</div>'


def shift_reds_html(report: dict) -> str:
    """The HTML twin of shift_red_lines: each red with the names of the people on shift when it began. Names are typed by people, so every one is escaped."""
    reds, shifts = report["reds"], report["shift_reds"]
    parts = [_html_note('Names only, for you to read. A red is counted for everyone who was on shift at that moment, and "on shift" means the person pressed Start shift.')]
    if not shifts["known"]:
        parts.append(_html_note("The staff records could not be read when this report was made, so who was on shift is not known."))
    if not reds:
        return "".join(parts) + _html_note("No red alarms this week.", _GREEN)
    rows = ""
    for alarm in reds[:MAX_RED_LINES]:
        names = alarm["on_shift"]
        who = "not known" if names is None else (", ".join(names) or "nobody")
        rows += (f'<tr><td style="padding:6px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:12.5px;line-height:1.5;">'
                 f'<span style="color:{_MUTED};">{_esc(local_time(alarm["when"].isoformat()))}</span> &middot; <b style="color:{_TEXT};">{_esc(label_of(alarm["playout"]))}</b>: {_esc(alarm["cause"])}'
                 f'<br><span style="color:{_MUTED};">on shift:</span> {_esc(who)}</td></tr>')
    parts.append(f'<table style="width:100%;border-collapse:collapse;">{rows}</table>')
    if len(reds) > MAX_RED_LINES:
        parts.append(_html_note(f"...and {_plural(len(reds) - MAX_RED_LINES, 'more red alarm')}"))
    if shifts["known"] and shifts["unknown"] and shifts["records_from"] is not None:
        parts.append(_html_note(f"Reds before the shift records start on {local_day(shifts['records_from'], '%a %d %b')} are shown as not known."))
    return "".join(parts)


def shift_people_html(shifts: dict) -> str:
    """The HTML twin of shift_people_lines: counts per person, in name order, with no conclusion drawn."""
    if not shifts["known"]:
        return _html_note("The staff records could not be read when this report was made.")
    parts = [_html_note("These are counts only, in name order, and the report draws no conclusion from them. Two or three people can be on shift at once, so one red can appear under several names.")]
    if not shifts["people"]:
        parts.append(_html_note("No one started a shift this week."))
    rows = ""
    for person in shifts["people"]:
        where = ", ".join(f"{playout} {count}" for playout, count in person["by_playout"].items())
        rows += (f'<tr><td style="padding:6px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:12.5px;line-height:1.5;"><b style="color:{_TEXT};">{_esc(person["name"])}</b>: '
                 f'{_esc(_plural(person["reds"], "red alarm"))} during {_esc(_plural(person["shifts"], "shift"))}, {_esc(fmt_duration(person["seconds"]))} on shift'
                 + (f'<br><span style="color:{_MUTED};">{_esc(where)}</span>' if where else "") + "</td></tr>")
    if rows:
        parts.append(f'<table style="width:100%;border-collapse:collapse;">{rows}</table>')
    if shifts["nobody"]:
        parts.append(_html_note(f"Began when nobody was on shift: {shifts['nobody']}"))
    if shifts["unknown"]:
        parts.append(_html_note(f"Not known (before the shift records start): {shifts['unknown']}"))
    if shifts["people"]:
        parts.append(_guarded(lambda: person_chart_html(shifts), "per-person"))
    return "".join(parts)


def playouts_now_html(server) -> str:
    """The current state of each of the six playouts. A playout the live status does not mention reads "unknown", never "healthy"."""
    if server is None:
        return _html_note("live status not available")
    rows = "".join(f'<tr><td style="padding:6px 10px 6px 0;color:{_MUTED};font-size:12.5px;vertical-align:top;width:34%;">{_esc(label_of(playout))}</td>'
                   f'<td style="padding:6px 0;color:{_TEXT2};font-size:13px;">{_esc(server["now_by_playout"][playout])}</td></tr>' for playout in PLAYOUTS)
    return f'<table style="width:100%;border-collapse:collapse;">{rows}</table>'


def _guarded(build, what: str) -> str:
    """A chart is a bonus, never a reason for the weekly report not to go out: if one cannot be built it is replaced by one line saying so (and the run says so too)."""
    try:
        return build()
    except Exception as error:  # noqa: BLE001
        print(f"warning: the {what} chart could not be drawn ({type(error).__name__})")
        return _html_note(f"The {what} chart could not be drawn. The numbers are in the sections around it.")


def _swatch(colour: str) -> str:
    """A small square of colour as a table cell (a styled span loses its size in some mail apps)."""
    return f'<td width="10" height="10" bgcolor="{colour}" style="width:10px;height:10px;background:{colour};font-size:0;line-height:0;">&nbsp;</td>'


def _legend_table(include_other: bool) -> str:
    """The six playouts and their colours, three to a row (plus the grey 'Not identified' when a chart needs it), for the charts that colour by playout."""
    items = [(label_of(p), PLAYOUT_COLORS[p]) for p in PLAYOUTS] + ([(OTHER_LABEL, OTHER_COLOR)] if include_other else [])
    cells = [(f'<td style="padding:3px 10px 3px 0;"><table role="presentation" cellpadding="0" cellspacing="0"><tr>{_swatch(colour)}'
              f'<td style="padding-left:6px;color:{_TEXT2};font-size:11.5px;">{_esc(label)}</td></tr></table></td>') for label, colour in items]
    return '<table role="presentation" cellpadding="0" cellspacing="0">' + "".join(f"<tr>{''.join(cells[i:i + 3])}</tr>" for i in range(0, len(cells), 3)) + "</table>"


def _legend_html(report: dict) -> str:
    return _legend_table(any(day["other"] for day in report["days"]))


def _hbar(parts: list) -> str:
    """A horizontal bar made of table cells: parts = [(kind, key, percent, colour)], drawn left to right with a small gap between them. No parts draws an empty track."""
    if not parts:
        return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr><td data-bar="none" width="1%" bgcolor="{_LINE}" '
                f'style="width:1%;height:10px;background:{_LINE};font-size:0;line-height:0;">&nbsp;</td><td style="font-size:0;">&nbsp;</td></tr></table>')
    cells = "".join(f'<td data-bar="{kind}"{f" data-seg={chr(34)}{_esc(key)}{chr(34)}" if key else ""} width="{pct:.2f}%" bgcolor="{colour}" '
                    f'style="width:{pct:.2f}%;height:10px;background:{colour};font-size:0;line-height:0;border-right:2px solid {_CARD};">&nbsp;</td>' for kind, key, pct, colour in parts)
    rest = 100 - sum(pct for _, _, pct, _ in parts)
    spacer = f'<td style="width:{rest:.2f}%;font-size:0;line-height:0;">&nbsp;</td>' if rest > 0.01 else ""
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr>{cells}{spacer}</tr></table>'


def person_chart_html(shifts: dict, limit=None) -> str:
    """Attached to the names: for each person, a bar of the hours they were on shift and a bar of the reds that began during it, coloured by playout. Name order, counts only: the
    owner reads it, the report draws no conclusion."""
    rows = person_chart_rows(shifts)[:limit]
    if not rows:
        return ""

    def line(label: str, bar: str, value: str) -> str:
        # Fixed column widths: left to itself the browser shrinks the bar column to the size of its (empty) content and a 48-hour bar looks like a stub.
        return (f'<tr><td width="27%" style="width:27%;padding:3px 8px 3px 0;color:{_MUTED};font-size:11.5px;white-space:nowrap;">{label}</td><td width="51%" style="width:51%;padding:3px 0;">{bar}</td>'
                f'<td width="22%" style="width:22%;padding:3px 0 3px 8px;color:{_TEXT};font-size:12px;font-weight:700;text-align:right;white-space:nowrap;">{_esc(value)}</td></tr>')

    body = ""
    for row in rows:
        reds = [("reds", playout, pct, PLAYOUT_COLORS.get(playout, OTHER_COLOR)) for playout, _count, pct in row["segments"] if pct > 0]
        body += (f'<tr><td colspan="3" data-person="{_esc(row["name"])}" style="padding:12px 0 2px;color:{_TEXT};font-size:13px;font-weight:700;">{_esc(row["name"])}</td></tr>'
                 + line("On shift", _hbar([("hours", "", row["hours_pct"], HOURS_COLOR)] if row["hours_pct"] > 0 else []), fmt_duration(row["seconds"]))
                 + line("Reds began", _hbar(reds), str(row["reds"])))
    other = any(playout not in PLAYOUT_COLORS for row in rows for playout, _count, _pct in row["segments"])
    note = _html_note("Counts only, in name order. Each bar is drawn on its own scale: hours against the longest total, reds against the largest count. "
                      "One red appears under everyone who was on shift when it began.")
    return (f'<div style="height:6px;"></div><div style="border-top:1px solid {_LINE};padding-top:4px;"></div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">{body}</table>'
            f'<div style="height:10px;"></div>{_legend_table(other)}<div style="height:8px;"></div>{note}')


def response_chart_rows(responses) -> list:
    """What the response chart draws: the people in name order (the same order as the counts), and for each person one bar per press in time order. Every bar is on ONE scale,
    so its width is its time as a share of the largest time in the whole chart. A press whose time was not measured has no width, and a week of all-zero times divides by nothing."""
    people = responses["people"] if responses else []
    top = max((ack["after_s"] for person in people for ack in person["acks"] if ack["after_s"] is not None), default=0)
    return [{"name": person["name"], "top": top,
             "bars": [{"label_when": local_time(ack["when"].isoformat()), "label_where": ack["label"], "after_s": ack["after_s"],
                       "pct": 100 * ack["after_s"] / top if top and ack["after_s"] is not None else 0.0} for ack in person["acks"]]} for person in people]


def response_chart_html(responses) -> str:
    """Attached to the names: for each person, one bar for every time they pressed I am on it, labelled with the day, time and playout of the failure. People in name order, bars in time
    order, one shared scale, the time written beside each bar. Time is not a playout, so the bars borrow no playout's colour."""
    rows = response_chart_rows(responses)
    if not rows:
        return ""
    body = ""
    for row in rows:
        body += f'<tr><td colspan="2" data-person="{_esc(row["name"])}" style="padding:12px 0 2px;color:{_TEXT};font-size:13px;font-weight:700;">{_esc(row["name"])}</td></tr>'
        if not row["bars"]:
            body += f'<tr><td colspan="2" style="padding:3px 0;color:{_MUTED};font-size:12px;">no acknowledgements this week</td></tr>'
        for bar in row["bars"][:MAX_BARS_PER_PERSON]:
            value = "time not measured" if bar["after_s"] is None else fmt_duration(bar["after_s"])
            track = _hbar([("response", "", bar["pct"], HOURS_COLOR)] if bar["pct"] > 0 else [])
            body += (f'<tr><td colspan="2" style="padding:6px 0 1px;color:{_MUTED};font-size:11.5px;">{_esc(bar["label_when"])} &middot; {_esc(bar["label_where"])}</td></tr>'
                     f'<tr><td width="78%" style="width:78%;padding:2px 0 3px;">{track}</td><td width="22%" style="width:22%;padding:2px 0 3px 8px;color:{_TEXT};font-size:12px;font-weight:700;text-align:right;">{_esc(value)}</td></tr>')
        extra = len(row["bars"]) - MAX_BARS_PER_PERSON
        if extra > 0:
            body += f'<tr><td colspan="2" style="padding:3px 0;color:{_MUTED};font-size:12px;">...and {_esc(_plural(extra, "more acknowledgement"))} (all are in the count above)</td></tr>'
    top = rows[0]["top"]
    scale = f" All bars share one scale: a bar that fills the width is {fmt_duration(top)}." if top else ""
    note = _html_note("Counts and times only, people in name order, each person's bars in time order, one bar for every acknowledgement." + scale)
    return (f'<div style="height:6px;"></div><div style="border-top:1px solid {_LINE};padding-top:4px;"></div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">{body}</table>'
            f'<div style="height:8px;"></div>{note}')


def responses_html(responses) -> str:
    """The HTML twin of response_lines, with the chart attached to the names. Names are typed by people, so every one is escaped."""
    if responses is None:
        return _html_note("The staff records could not be read when this report was made.")
    failures = responses["failures"]
    parts = [_html_note(RESPONSE_INTRO), _html_note(f"{_plural(len(failures), 'failure')} recorded this week." if failures else "No failures were recorded this week.")]
    rows = ""
    for failure in failures[:MAX_FAILURE_LINES]:
        shown = "Acknowledged: " if failure["acks"] else ""
        rows += (f'<tr><td style="padding:6px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:12.5px;line-height:1.5;">'
                 f'<span style="color:{_MUTED};">{_esc(local_time(failure["when"].isoformat()))}</span> &middot; <b style="color:{_TEXT};">{_esc(failure["label"])}</b>'
                 f'<br><span style="color:{_MUTED};">On shift: </span>{_esc(_on_shift_text(failure))}'
                 f'<br><span style="color:{_MUTED};">{shown}</span>{_esc(_ack_text(failure))}'
                 f'<br>{_esc(_done_text(failure))}</td></tr>')
    if rows:
        parts.append(f'<div style="color:{_MUTED};font-size:12.5px;margin:8px 0 2px;">Failures, oldest first</div><table style="width:100%;border-collapse:collapse;">{rows}</table>')
    if len(failures) > MAX_FAILURE_LINES:
        parts.append(_html_note(f"...and {_plural(len(failures) - MAX_FAILURE_LINES, 'more failure')}"))
    people = "".join(f'<tr><td style="padding:6px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:12.5px;line-height:1.5;"><b style="color:{_TEXT};">{_esc(person["name"])}</b>: '
                     f'{_esc(_person_response_text(person, bool(responses["before_count"])))}</td></tr>' for person in responses["people"])
    if people:
        parts.append(f'<div style="color:{_MUTED};font-size:12.5px;margin:12px 0 2px;">By person, in name order</div><table style="width:100%;border-collapse:collapse;">{people}</table>')
    else:
        parts.append(_html_note("No one has a shift or a press to count this week."))
    parts += [_html_note(note) for note in _response_notes(responses)]
    if responses["people"]:
        parts.append(_guarded(lambda: response_chart_html(responses), "response-time"))
    return "".join(parts)


def day_columns_html(report: dict) -> str:
    """One column per day, stacked by playout in the fixed order and colours (the first playout at the bottom), with the day's total above it. Zero days are an empty column."""
    days = report["days"]
    per_red = column_px_per_red(max(day["count"] for day in days))
    cells, labels = "", ""
    for day in days:
        segments = stack_segments({**day["by_playout"], "other": day["other"]}, per_red)
        gap = f'<tr><td height="{SEGMENT_GAP_PX}" style="height:{SEGMENT_GAP_PX}px;font-size:0;line-height:0;">&nbsp;</td></tr>'
        rows = [f'<tr><td bgcolor="{PLAYOUT_COLORS.get(key, OTHER_COLOR)}" height="{px}" title="{_esc(label_of(key) if key in PLAYOUT_COLORS else OTHER_LABEL)}: {count}" '
                f'style="height:{px}px;background:{PLAYOUT_COLORS.get(key, OTHER_COLOR)};font-size:0;line-height:0;">&nbsp;</td></tr>' for key, count, px in reversed(segments)]
        stack = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{gap.join(rows)}</table>' if segments else ""
        total = (f'<div style="color:{_TEXT};font-size:11px;font-weight:700;line-height:14px;padding-bottom:3px;">{day["count"]}</div>' if day["count"]
                 else f'<div style="color:{_MUTED};font-size:11px;line-height:14px;padding-bottom:3px;">0</div>')
        cells += f'<td data-column="{day["date"]}" align="center" valign="bottom" style="padding:0 3px;border-bottom:1px solid {_LINE};">{total}{stack}</td>'
        weekday, number = (day["pretty"].split() + ["", ""])[:2]
        labels += f'<td align="center" style="padding-top:5px;color:{_MUTED};font-size:10px;line-height:1.3;">{_esc(weekday)}<br>{_esc(number)}</td>'
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;"><tr>{cells}</tr><tr>{labels}</tr></table>'
            f'<div style="height:12px;"></div>{_legend_html(report)}')




# ---- The shared pieces (the mail and the full report draw the same numbers the same way) ---------------------------------------------------------------------
def _blend(low: str, high: str, share: float) -> str:
    """A colour `share` of the way (0 to 1) from the hex colour `low` to `high`."""
    share = min(1.0, max(0.0, share))
    mixed = [round(int(low[i:i + 2], 16) + (int(high[i:i + 2], 16) - int(low[i:i + 2], 16)) * share) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(mixed)


def _known_total(report: dict) -> tuple:
    """(the measured time at red over the week's incidents with each stretch of time counted once, how many incidents had a measured time)."""
    measured = [i for i in report["incidents"] if i["known_s"] is not None]
    return known_time(report["incidents"]) or 0.0, len(measured)


def status_of(report: dict) -> tuple:
    """(the status word, its colour, one sentence): the headline of the whole report. Counts and a comparison with the week before; no judgement word."""
    count, before = len(report["incidents"]), report["incidents_before_count"]
    if not count:
        return "ALL CLEAR", _GREEN, f"No critical incidents on any of the six playouts this week. The week before had {before}."
    trend = "the same as" if count == before else (f"{count - before} more than" if count > before else f"{before - count} fewer than")
    alarms = len(report["reds"])
    sentence = (f"{_plural(count, 'critical incident')} across {report['playouts_hit']} of {len(PLAYOUTS)} playouts ({_plural(alarms, 'alarm')} in all): {trend} the week before, which had {before}.")
    return f"{_plural(count, 'CRITICAL INCIDENT')}".upper(), _RED, sentence


def kpis(report: dict) -> list:
    """The four numbers under the headline: (label, value, small note, value colour)."""
    count, before = len(report["incidents"]), report["incidents_before_count"]
    known, measured = _known_total(report)
    cover = report["coverage"]
    if report["staff"] is None:
        cover_value, cover_note = "not known", "the staff records could not be read"
    elif cover is None:
        cover_value, cover_note = "none", "no shift was recorded"
    else:
        cover_value, cover_note = f"{cover['pct']:.0f}%", "of the week had someone on shift"
    return [("Critical incidents", str(count), f"last week {before}", _RED if count else _GREEN),
            ("Playouts affected", f"{report['playouts_hit']} of {len(PLAYOUTS)}", f"{_plural(len(report['reds']), 'alarm')} in all", _TEXT),
            ("Time at critical", fmt_duration(known) if measured else "none recorded", f"alarm to stop, {measured} of {_plural(count, 'incident')}" if measured else ("no stop recorded yet" if count else "no incident"), _TEXT),
            ("Shift cover", cover_value, cover_note, _TEXT)]


def summary_sentences(report: dict) -> list:
    """Three to five plain sentences, most important first: what happened, the main cause, the measured time, who covered, the state now."""
    lines = [status_of(report)[2]]
    table = report["cause_table"]
    if table:
        top = table[0]
        lines.append(f"Most common cause: {top['label'].lower()} ({top['incidents']} of {_plural(len(report['incidents']), 'incident')}).")
        known, measured = _known_total(report)
        if measured:
            worst = report["longest_incident"]
            lines.append(f"Time from alarm to stop: {fmt_duration(known)} over {measured} of {_plural(len(report['incidents']), 'incident')} with a recorded stop. "
                         f"The longest was {label_of(worst['playout'])} on {local_day(worst['start'], '%a %d %b')}, {fmt_duration(worst['known_s'])}.")
        else:
            lines.append("No stop time is recorded for this week's alarms yet: the watchdog began recording when each alarm stops on 16 Nov 2026.")
    duty, cover = report["staff"], report["coverage"]
    if duty is None:
        lines.append("The staff records could not be read, so who was on shift is not known.")
    elif not duty["shifts"]:
        lines.append("No one started a shift this week.")
    else:
        share = f" and covered {cover['pct']:.0f}% of the week" if cover else ""
        lines.append(f"{_people(len(duty['people']))} worked {_plural(len(duty['shifts']), 'shift')}{share}; the most on shift at the same time was {duty['peak']}.")
    server = report["server"]
    if server is not None:
        lines.append(f"Right now {server['healthy_now']} of {server['total_now']} playouts are healthy and the standby watchdog is {str(server['standby_state'] or 'unknown').lower()}.")
    return lines


def _short_when(moment) -> str:
    """A time for a table cell: day, date, clock, in the report's zone (Sun 15 Nov 08:11 PM)."""
    return local_day(moment, "%a %d %b %I:%M %p")


def _stopped_text(incident: dict) -> str:
    """When the alarm stopped, from the listener's own record. A dash when none was recorded (an alarm from before stops were recorded); "still critical" while it is going on."""
    if incident.get("ongoing"):
        return "still critical"
    return "-" if incident["known_s"] is None else _short_when(incident["end"])


def _incident_length(incident: dict) -> str:
    """How long the incident lasted from its start to its stop. A dash when there is no stop to measure to; never zero."""
    if incident.get("ongoing"):
        return "ongoing"
    if incident["known_s"] is None:
        return "-"
    return fmt_duration(incident["known_s"]) if incident["all_measured"] else f"at least {fmt_duration(incident['known_s'])}"


def _any_dash(report: dict) -> bool:
    return any(i["known_s"] is None and not i.get("ongoing") for i in report["incidents"])


DASH_NOTE = "A dash means the watchdog recorded no stop time for that alarm (it began recording when each alarm stops on 16 Nov 2026, so earlier alarms have none)."


def _who_text(names) -> str:
    return "not known" if names is None else (", ".join(names) or "nobody")


def person_incident_counts(report: dict) -> dict:
    """{person name: incidents that began while that person was on shift}. One incident counts for everyone on shift at its start; unknown shifts count for nobody."""
    counts: dict = {}
    for incident in report["incidents"]:
        for name in incident["on_shift"] or []:
            counts[name] = counts.get(name, 0) + 1
    return counts


def incident_shift_facts(report: dict) -> dict:
    """{"nobody": incidents that began with nobody on shift, "unknown": incidents whose shift is not known}. Facts, never a verdict."""
    nobody = sum(1 for i in report["incidents"] if i["on_shift"] == [])
    unknown = sum(1 for i in report["incidents"] if i["on_shift"] is None)
    return {"nobody": nobody, "unknown": unknown}


def _people(count: int) -> str:
    return f"{count} {'person' if count == 1 else 'people'}"


def _td(text: str, extra: str = "") -> str:
    return f'<td style="padding:8px 8px 8px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:13px;line-height:1.45;vertical-align:top;{extra}">{text}</td>'


def _th(text: str, extra: str = "") -> str:
    return f'<th align="left" style="padding:6px 8px 6px 0;color:{_MUTED};font-size:11px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;{extra}">{text}</th>'


def _meter(pct: float, color: str) -> str:
    """A thin bar made of two table cells, `pct` of the width filled."""
    pct = max(0.0, min(100.0, pct))
    fill = f'<td width="{pct:.1f}%" bgcolor="{color}" style="width:{pct:.1f}%;height:7px;background:{color};font-size:0;line-height:0;">&nbsp;</td>' if pct > 0 else ""
    rest = f'<td bgcolor="{_LINE}" style="height:7px;background:{_LINE};font-size:0;line-height:0;">&nbsp;</td>'
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-top:4px;"><tr>{fill}{rest}</tr></table>'


def cause_table_html(report: dict, full: bool = False) -> str:
    """What went red, grouped by cause: how many incidents and where. The detail page adds each group's incidents, folded; the mail and the PDF show the table only."""
    rows = report["cause_table"]
    if not rows:
        return _html_note("No critical incidents this week.", _GREEN)
    body = ""
    for row in rows[:EMAIL_CAUSE_ROWS]:
        why = next((text for key, _label, text in CAUSE_GROUPS if key == row["key"]), "")
        label = f'<b style="color:{_TEXT};">{_esc(row["label"])}</b>' + (f'<div style="color:{_MUTED};font-size:11.5px;">{_esc(why)}</div>' if full else "")
        where = _esc(", ".join(label_of(p) for p in row["playouts"]))
        body += f'<tr data-group="{_esc(row["key"])}">{_td(label)}{_td(str(row["incidents"]), "font-weight:700;color:" + _TEXT + ";text-align:center;")}{_td(where)}</tr>'
    head = f'<tr>{_th("Cause")}{_th("Incidents", "text-align:center;")}{_th("Where")}</tr>'
    table = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{head}{body}</table>'
    return table + (_group_details(report) if full else "")


def _log_row(incident: dict, with_cause: bool) -> str:
    """One incident as a table row: began, playout (and cause in the full report), who was on shift, when it stopped, how long it lasted."""
    playout = "<b>" + _esc(label_of(incident["playout"])) + "</b>"
    if with_cause:
        playout += f'<div style="color:{_MUTED};font-size:11.5px;">{_esc("; ".join(incident["causes"]))}</div>'
    stop_color = _RED if incident.get("ongoing") else _TEXT2
    return (f'<tr data-incident="{_esc(incident["start"].isoformat())}|{_esc(incident["playout"])}">{_td(_esc(_short_when(incident["start"])), "white-space:nowrap;")}{_td(playout)}'
            f'{_td(_esc(_who_text(incident["on_shift"])))}{_td(_esc(_stopped_text(incident)), "white-space:nowrap;color:" + stop_color + ";")}{_td(_esc(_incident_length(incident)), "white-space:nowrap;")}</tr>')


LOG_HEAD = f'<tr>{_th("Began")}{_th("Playout")}{_th("On shift")}{_th("Stopped")}{_th("Length")}</tr>'


def _group_details(report: dict) -> str:
    """Folded lists, one per cause group: every incident with when it began, the playout and cause, who was on shift, when it stopped and how long it lasted."""
    parts = []
    for row in report["cause_table"]:
        items = "".join(_log_row(incident, True) for incident in row["items"][:MAX_INCIDENT_LINES])
        more = len(row["items"]) - MAX_INCIDENT_LINES
        tail = _html_note(f"...and {_plural(more, 'more incident')}") if more > 0 else ""
        parts.append(_fold(f"{_esc(row['label'])}: {_plural(row['incidents'], 'incident')}",
                           f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{LOG_HEAD}{items}</table>{tail}', False))
    return "".join(parts) + (_html_note(DASH_NOTE) if _any_dash(report) else "")


def _fold(title_html: str, body_html: str, open_: bool = False) -> str:
    """A small folding block inside a section (a native details element: it works in a browser with no script)."""
    return (f'<details class="fold"{" open" if open_ else ""} style="margin-top:10px;"><summary style="cursor:pointer;color:{_ACCENT};font-size:13px;font-weight:600;padding:4px 0;">{title_html}</summary>'
            f'<div style="padding:4px 0 6px;">{body_html}</div></details>')


def _hour_axis(label_px: int = 52) -> str:
    labels = ["12a", "3a", "6a", "9a", "12p", "3p", "6p", "9p"]
    return f'<td width="{label_px}"></td>' + "".join(f'<td colspan="3" width="12%" style="padding:0 0 3px;color:{_MUTED};font-size:9.5px;line-height:1.2;text-align:left;">{label}</td>' for label in labels)


def grid_html(report: dict, titles: bool = False, wide: bool = False) -> str:
    """The week at a glance: a row of 24 hour cells for each day, the top strip red where an incident was red, the bottom strip blue where somebody was on shift (a deeper blue for more of the
    hour). A grey cell is not known (outside the week, or before the staff records begin). `titles` adds a hover text to every cell (the detail page; a mail app drops them anyway). `wide` is
    the paper variant: the day labels get room to stay on one line and the legend sits in one row."""
    label_px, per_row = (86, 5) if wide else (52, 2)
    body = ""
    for row in report["grid"]:
        top, low = "", ""
        for cell in row["cells"]:
            hour = cell["hour"]
            if cell["outside"]:
                tint_top = tint_low = _CELL_UNKNOWN
                note = "outside the week"
            else:
                tint_top = _RED if cell["reds"] else _CELL_QUIET
                tint_low = _CELL_UNKNOWN if cell["staffed"] is None else (_blend(_SHIFT_LOW, _ACCENT, cell["staffed"]) if cell["staffed"] > 0 else "#f7f1ea")
                note = f"{_plural(cell['reds'], 'critical incident')}" if cell["reds"] else "no incident"
                note += "; shift cover not known" if cell["staffed"] is None else f"; someone on shift for {round(cell['staffed'] * 60)} of 60 minutes"
            # The mail carries the bare cells (a mail app drops titles anyway, and 384 cells with attributes would push the mail toward Gmail's clipping size); the full report names every cell.
            if titles:
                label = f' title="{_esc(row["pretty"])} {hour:02d}:00, {_esc(note)}"'
                top += f'<td data-cell="{row["date"]}|{hour}|incident"{label} bgcolor="{tint_top}" height="9" style="background:{tint_top};font-size:0;line-height:0;border-right:1px solid {_SHEET};">&nbsp;</td>'
                low += f'<td data-cell="{row["date"]}|{hour}|shift"{label} bgcolor="{tint_low}" height="9" style="background:{tint_low};font-size:0;line-height:0;border-right:1px solid {_SHEET};">&nbsp;</td>'
            else:
                top += f'<td bgcolor="{tint_top}" height="9" style="font-size:0;line-height:0;">&nbsp;</td>'
                low += f'<td bgcolor="{tint_low}" height="9" style="font-size:0;line-height:0;">&nbsp;</td>'
        day = f'<td rowspan="2" width="{label_px}" style="padding:0 6px 0 0;color:{_TEXT2};font-size:10.5px;line-height:1.1;vertical-align:middle;">{_esc(row["pretty"])}</td>'
        body += f'<tr>{day}{top}</tr><tr>{low}</tr><tr><td colspan="25" style="height:4px;font-size:0;line-height:0;">&nbsp;</td></tr>'
    # Two items to a row, never one long row: a row of five cannot wrap, and on a phone it was wider than the screen (measured 2026-11-16).
    items = [f'{_swatch(colour)}<td style="padding:2px 14px 2px 5px;color:{_TEXT2};font-size:11.5px;">{_esc(text)}</td>'
             for colour, text in ((_RED, "Critical incident"), (_CELL_QUIET, "No incident"), (_ACCENT, "Someone on shift"), ("#f7f1ea", "Nobody on shift"), (_CELL_UNKNOWN, "Not known"))]
    legend = ('<table role="presentation" data-legend="1" cellpadding="0" cellspacing="0">' + "".join(f"<tr>{''.join(items[i:i + 2])}</tr>" for i in range(0, len(items), per_row)) + "</table>")
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;"><tr>{_hour_axis(label_px)}</tr>{body}</table>'
            f'<div style="height:6px;"></div>{legend}'
            f'<div style="color:{_MUTED};font-size:11.5px;margin-top:6px;">Each box is one hour, {zone_label()}. Top strip: was a critical incident red. Bottom strip: was somebody on shift.</div>')


def shifts_table_html(report: dict, limit: int = EMAIL_PEOPLE_ROWS, brief: bool = False) -> str:
    """Who was on shift for how long: a row per person with shifts, time on shift (with a bar), longest shift, and the incidents that began during their shifts; then cover and the counts of
    incidents that began with nobody on shift. Names are typed by people, so every one is escaped."""
    duty, shifts = report["staff"], report["shift_reds"]
    if duty is None or not shifts["known"]:
        return _html_note("The staff records could not be read when this report was made, so who was on shift is not known.")
    if not duty["shifts"]:
        return _html_note("No one started a shift this week.")
    people = shifts["people"][:limit]
    top = max((p["seconds"] for p in people), default=0)
    counts = person_incident_counts(report)
    body = ""
    for person in people:
        pct = 100 * person["seconds"] / top if top else 0.0
        body += (f'<tr data-person="{_esc(person["name"])}">{_td("<b style=" + chr(34) + "color:" + _TEXT + ";" + chr(34) + ">" + _esc(person["name"]) + "</b>")}{_td(str(person["shifts"]), "text-align:center;")}'
                 f'{_td(_esc(fmt_duration(person["seconds"])) + _meter(pct, HOURS_COLOR), "width:34%;")}{_td(_esc(fmt_duration(person["longest_s"])), "white-space:nowrap;")}'
                 f'{_td(str(counts.get(person["name"], 0)), "text-align:center;")}</tr>')
    head = f'<tr>{_th("Person")}{_th("Shifts", "text-align:center;")}{_th("Time on shift")}{_th("Longest")}{_th("Incidents began", "text-align:center;")}</tr>'
    table = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{head}{body}</table>'
    notes = []
    cover = report["coverage"]
    if cover is not None:
        since_note = "" if cover["from"] <= report["since"] else f", counted from {local_day(cover['from'], '%a %d %b')} when the staff records begin"
        notes.append(f"Somebody was on shift for {fmt_duration(cover['covered_s'])} of the {fmt_duration(cover['considered_s'])} considered ({cover['pct']:.0f}%){since_note}. The most on shift at the same time was {duty['peak']}.")
    facts = incident_shift_facts(report)
    if report["incidents"]:
        notes.append(f"{_plural(facts['nobody'], 'incident')} began when nobody was on shift" + (f"; {facts['unknown']} not known (before the shift records start)." if facts["unknown"] else "."))
    if not brief:                                          # on paper this definition is in the footnotes of the last page
        notes.append('"On shift" means the person pressed Start shift. Two or three people can be on at once, so one incident counts under every name that was on shift when it began.')
    if len(shifts["people"]) > limit:
        notes.append(f"...and {_people(len(shifts['people']) - limit)} more not listed here.")
    return table + "".join(_html_note(note) for note in notes)


def shift_gantt_html(report: dict, limit: int = MAX_SHIFT_LINES, wide: bool = False) -> str:
    """Every shift of the week as a bar on one time axis (the whole week, New York time at the edges), with the person, the start and finish in Abuja time and the length. Cut at
    MAX_SHIFT_LINES with a count of the rest."""
    duty = report["staff"]
    if duty is None or not duty["shifts"]:
        return ""
    since, until = report["since"], report["until"]
    week = (until - since).total_seconds()
    rows = ""
    label, pad, size = (54, 2, 10.5) if wide else (30, 5, 12)          # on paper the name, the start, the finish and the length are ONE line (the note says the times are Abuja time)
    def when_text(shift: dict) -> str:
        text = f"{_when(shift['start'])} to {_shift_end(shift)}"
        return text.replace(" WAT", "") if wide else text

    for shift in duty["shifts"][:limit]:
        stops = _stops_of(shift, until)                      # the same rule that counts a shift's hours: its end, the report time for an open shift, the 48 hour mark for one nobody ended
        left = max(0.0, (max(shift["start"], since) - since).total_seconds() / week * 100)
        width = max(0.6, (min(stops, until) - max(shift["start"], since)).total_seconds() / week * 100)
        width = min(width, 100 - left)
        track = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr><td width="{left:.2f}%" style="width:{left:.2f}%;height:9px;font-size:0;line-height:0;">&nbsp;</td>'
                 f'<td width="{width:.2f}%" bgcolor="{HOURS_COLOR}" style="width:{width:.2f}%;height:9px;background:{HOURS_COLOR};font-size:0;line-height:0;">&nbsp;</td><td style="font-size:0;line-height:0;">&nbsp;</td></tr></table>')
        rows += (f'<tr data-shift="{_esc(shift["name"])}"><td width="{label}%" style="width:{label}%;padding:{pad}px 8px {pad}px 0;border-top:1px solid {_LINE};color:{_TEXT2};font-size:{size}px;line-height:1.35;vertical-align:top;">'
                 f'<b style="color:{_TEXT};">{_esc(shift["name"])}</b>{" &nbsp;" if wide else "<br>"}<span style="color:{_MUTED};">{_esc(when_text(shift))}</span></td>'
                 f'<td style="padding:{pad}px 0;border-top:1px solid {_LINE};vertical-align:middle;">{track}</td></tr>')
    more = len(duty["shifts"]) - limit
    note = _html_note("The bar spans the whole week. Times are Abuja time (WAT)." if wide else
                      f"The bar spans the whole week, from {local_time(since.isoformat())} to {local_time(until.isoformat())}. Start and finish are written in Abuja time (WAT).")
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">{rows}</table>{note}' + (_html_note(f"...and {_plural(more, 'more shift')}") if more > 0 else "")


def by_playout_html(report: dict) -> str:
    """The six playouts, each on its own: incidents, alarms and the measured time. A quiet playout is a row at zero, not a missing row."""
    counts = {p: 0 for p in PLAYOUTS}
    measured = {p: 0 for p in PLAYOUTS}
    for incident in report["incidents"]:
        if incident["playout"] in counts:
            counts[incident["playout"]] += 1
            if incident["known_s"] is not None:
                measured[incident["playout"]] += 1
    known = {p: known_time([i for i in report["incidents"] if i["playout"] == p]) or 0.0 for p in PLAYOUTS}          # each stretch of time once, however many incidents share it
    top = max(counts.values(), default=0)
    body = ""
    for playout in PLAYOUTS:
        pct = 100 * counts[playout] / top if top else 0.0
        time_text = fmt_duration(known[playout]) if measured[playout] else ("none" if not counts[playout] else "-")
        body += (f'<tr data-playout="{_esc(playout)}">{_td("<b style=" + chr(34) + "color:" + _TEXT + ";" + chr(34) + ">" + _esc(label_of(playout)) + "</b>")}{_td(str(counts[playout]) + _meter(pct, PLAYOUT_COLORS[playout]), "width:36%;")}'
                 f'{_td(str(report["by_playout"][playout]["reds"]), "text-align:center;")}{_td(_esc(time_text), "white-space:nowrap;")}</tr>')
    head = f'<tr>{_th("Playout")}{_th("Incidents")}{_th("Alarms", "text-align:center;")}{_th("Time at critical")}</tr>'
    loose = "".join(_html_note(f"{item['key']}: {_plural(item['reds'], 'red alarm')} (could not be matched to a player)") for item in report["unidentified"])
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{head}{body}</table>{loose}'


# ---- The three pages ---------------------------------------------------------------------------------------------------------------------------------------
def _title_block(report: dict) -> str:
    since, until = report["since"], report["until"]
    return f"{local_day(since, '%B %d')} &ndash; {local_day(until, '%B %d, %Y')} &middot; {zone_label()}"


def _kpi_cell(label: str, value: str, note: str, color: str) -> str:
    return (f'<td class="kpi-cell" width="50%" valign="top" style="padding:4px;width:50%;"><div style="background:{_SOFT};border:1px solid {_LINE};border-radius:10px;padding:12px 12px;">'
            f'<div style="color:{_MUTED};font-size:10px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;line-height:1.4;">{_esc(label)}</div>'
            f'<div style="color:{color};font-size:24px;font-weight:700;margin-top:4px;line-height:1.2;">{_esc(value)}</div>'
            f'<div style="color:{_MUTED};font-size:11.5px;margin-top:2px;line-height:1.35;">{_esc(note)}</div></div></td>')


def _kpi_grid(report: dict) -> str:
    cells = [_kpi_cell(*item) for item in kpis(report)]
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr>{cells[0]}{cells[1]}</tr><tr>{cells[2]}{cells[3]}</tr></table>')


def _status_html(report: dict) -> str:
    word, color, sentence = status_of(report)
    return (f'<div><span style="display:inline-block;background:{color};color:#ffffff;font-size:12px;font-weight:700;letter-spacing:.08em;padding:5px 12px;border-radius:999px;">{_esc(word)}</span></div>'
            f'<div style="color:{_TEXT};font-size:15.5px;line-height:1.5;margin-top:10px;">{_esc(sentence)}</div>')


def _mail_block(title: str, body: str) -> str:
    return (f'<tr><td class="pad" style="padding:18px 28px 6px;"><div style="color:{_NAVY};font-size:12px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;border-bottom:2px solid {_NAVY};'
            f'padding-bottom:6px;margin-bottom:10px;">{_esc(title)}</div>{body}</td></tr>')


def render_email(report: dict, has_pdf: bool = False) -> str:
    """The SHORT mail: the headline, four numbers, what went red grouped by cause, the week at a glance, and who was on shift for how long. Everything long is in the attachment."""
    # The mail never promises a PDF it does not carry: with no PDF there is no note at all, because the mail is complete without it.
    attach = (f'<div style="background:{_SOFT};border:1px solid {_LINE};border-radius:10px;padding:14px 16px;color:{_TEXT2};font-size:13.5px;line-height:1.55;">'
              f'<b style="color:{_TEXT};">The full report is attached as a PDF</b> (three pages, it opens on any phone): charts of the week, who was on shift and when, and the incidents worth a look.</div>'
              if has_pdf else "")
    return f"""\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<style>
  @media only screen and (max-width: 480px) {{
    .kpi-cell {{ display:block !important; width:100% !important; padding:4px 0 !important; }}
    .pad {{ padding-left:16px !important; padding-right:16px !important; }}
  }}
</style>
</head>
<body style="margin:0;padding:22px 10px;background:{_BG};font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr><td align="center">
<table role="presentation" width="640" cellpadding="0" cellspacing="0" style="width:100%;max-width:640px;background:{_SHEET};border:1px solid {_LINE};border-collapse:separate;border-radius:12px;">
  <tr><td class="pad" bgcolor="{_NAVY}" style="background:{_NAVY};padding:22px 28px;border-radius:12px 12px 0 0;">
    <table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;"><tr>
      <td style="padding:0 14px 0 0;"><img src="cid:{LOGO_CID}" width="40" height="40" alt="Clarix Watchdog" style="display:block;border-radius:9px;border:0;"></td>
      <td><div style="color:{_ON_NAVY};font-size:11px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;">Station &middot; Weekly report</div>
          <div style="color:#ffffff;font-size:22px;font-weight:700;margin-top:3px;letter-spacing:-.01em;">Broadcast Playout Report</div>
          <div style="color:{_ON_NAVY};font-size:12.5px;margin-top:3px;">{_title_block(report)}</div></td>
    </tr></table>
  </td></tr>
  <tr><td class="pad" style="padding:22px 28px 8px;">{_status_html(report)}</td></tr>
  <tr><td class="pad" style="padding:6px 24px 4px;">{_kpi_grid(report)}</td></tr>
  <tr><td class="pad" style="padding:0;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">
  {_mail_block("What went red, grouped", _guarded(lambda: cause_table_html(report), "cause"))}
  {_mail_block("Incidents by day", _by_day_html(report))}
  {_mail_block("The week at a glance", _guarded(lambda: grid_html(report), "week-grid"))}
  {_mail_block("Shifts: who was on, for how long", _guarded(lambda: shifts_table_html(report), "shifts"))}
  </table></td></tr>
  {f'<tr><td class="pad" style="padding:18px 28px 8px;">{attach}</td></tr>' if attach else ""}
  <tr><td class="pad" align="center" style="padding:6px 28px 22px;"><a href="{DASHBOARD_URL}" style="display:inline-block;background:{_ACCENT};color:#ffffff;text-decoration:none;font-size:13px;font-weight:600;padding:10px 22px;border-radius:8px;">Open the live dashboard</a></td></tr>
  <tr><td class="pad" style="padding:12px 28px 18px;border-top:1px solid {_LINE};color:{_MUTED};font-size:11px;line-height:1.5;text-align:center;">Clarix Broadcast Watchdog &middot; Station &middot; a critical incident is the red alarms of one playout less than 10 minutes apart; routine informational events are not counted</td></tr>
</table>
</td></tr></table>
</body></html>"""


def _section(title: str, body: str, open_: bool = False, note: str = "") -> str:
    """One folding section of the full report. `note` is the one-line status shown on the closed bar, so a reader can skip it knowing what it holds."""
    shown = f'<span class="note">{_esc(note)}</span>' if note else ""
    return f'<details class="sec"{" open" if open_ else ""}><summary><span class="t">{_esc(title, quote=False)}</span>{shown}</summary><div class="b">{body}</div></details>'


FULL_STYLE = f"""
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:24px 12px 40px; background:{_BG}; color:{_TEXT}; font:15px/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  .sheet {{ max-width:900px; margin:0 auto; background:{_SHEET}; border:1px solid {_LINE}; border-radius:12px; overflow:hidden; }}
  .band {{ background:{_NAVY}; color:#ffffff; padding:26px 30px; }}
  .band .eyebrow {{ color:{_ON_NAVY}; font-size:11px; font-weight:700; letter-spacing:.14em; text-transform:uppercase; }}
  .band h1 {{ margin:4px 0 2px; font-size:26px; letter-spacing:-.01em; }}
  .band .when {{ color:{_ON_NAVY}; font-size:13px; }}
  .pad {{ padding:22px 30px 10px; }}
  .tools {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; padding:0 30px 14px; }}
  .tools button {{ font:inherit; font-size:13px; font-weight:600; min-height:44px; padding:8px 16px; border-radius:8px; border:1px solid {_ACCENT}; background:#ffffff; color:{_ACCENT}; cursor:pointer; }}
  .tools button:focus-visible, summary:focus-visible {{ outline:3px solid {_ACCENT}; outline-offset:2px; }}
  .tools .hint {{ color:{_MUTED}; font-size:12.5px; }}
  details.sec {{ border-top:1px solid {_LINE}; }}
  details.sec > summary {{ list-style:none; cursor:pointer; display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; padding:16px 30px; min-height:44px; }}
  details.sec > summary::-webkit-details-marker {{ display:none; }}
  details.sec > summary::before {{ content:""; flex:none; width:8px; height:8px; border-right:2px solid {_NAVY}; border-bottom:2px solid {_NAVY}; transform:rotate(-45deg); align-self:center; }}
  details.sec[open] > summary::before {{ transform:rotate(45deg); }}
  details.sec > summary .t {{ color:{_NAVY}; font-size:13px; font-weight:700; letter-spacing:.08em; text-transform:uppercase; }}
  details.sec > summary .note {{ color:{_MUTED}; font-size:13px; }}
  details.sec > .b {{ padding:0 30px 20px; }}
  .kpis {{ padding:6px 26px 6px; }}
  .cols {{ display:grid; grid-template-columns:1fr 1fr; gap:0 24px; }}
  @media (max-width:640px) {{ .cols {{ grid-template-columns:1fr; }} .band, .pad, .tools, details.sec > summary, details.sec > .b {{ padding-left:16px; padding-right:16px; }} }}
  @media (max-width:420px) {{ .kpi-cell {{ display:block !important; width:100% !important; padding:4px 0 !important; }} }}
  @media print {{
    body {{ background:#ffffff; padding:0; }}
    .sheet {{ border:0; border-radius:0; max-width:none; }}
    .tools {{ display:none; }}
    details.sec > summary::before {{ display:none; }}
    details > summary {{ list-style:none; }}
    details > summary::-webkit-details-marker {{ display:none; }}
    details.sec:not([open]) > .b, details.fold:not([open]) > div {{ display:block; }}
    details::details-content {{ content-visibility:visible; display:block; }}
  }}
  @media (prefers-reduced-motion: reduce) {{ * {{ transition:none !important; animation:none !important; }} }}
"""

FULL_SCRIPT = """
  function setAll(open) { var all = document.querySelectorAll("details.sec, details.fold"); for (var i = 0; i < all.length; i += 1) { all[i].open = open; } }
  document.getElementById("expand").addEventListener("click", function () { setAll(true); });
  document.getElementById("collapse").addEventListener("click", function () { setAll(false); });
"""


def _how_to_read(report: dict) -> str:
    items = [
        "A critical incident is the red alarms of one playout less than 10 minutes apart (the same rule the Staff page uses), so a playout that flaps is one incident and not eight. MAIN and BACKUP-SERVER each run a USA and a Caribbean playout, and each is counted on its own: six playouts on four machines.",
        "Stopped and Length come from the moment the watchdog recorded each alarm ending (recorded since 16 Nov 2026). A dash means no stop was recorded for that alarm: it is never counted as zero, and a total is a lower bound.",
        '"On shift" means the person pressed Start shift on the Staff page; it does not say they were at a desk. The report draws no conclusion from who was on shift when: it prints the facts.',
        "Shift times are written in Abuja time (WAT, UTC+1, no clock change), where the office PCs are. Everything else is in New York time, the zone of the dashboard and the alert e-mails.",
        f"The week is the seven days to {local_time(report['until'].isoformat())}. The week before is counted the same way for the comparison.",
    ]
    return "".join(_html_note(text) for text in items)


def _watchdog_html(report: dict) -> str:
    server = report["server"]
    if server is None:
        return _html_note("The live status could not be read when this report was made.")
    facts = [("Main watchdog", f"running {fmt_uptime(server['up_days'])} since its last update; {server['heartbeats_total']} heartbeats received since then (about {server['per_minute']} a minute)"),
             ("Standby watchdog", f"{str(server['standby_state'] or 'unknown').lower()}; it went silent {server['standby_down_events']} time(s) this week"),
             ("Alerting node / client access", f"{server['preferred']} / {server['access']}"),
             ("Server load now", f"CPU {server['cpu']}%, memory {server['mem']}%, disk {server['disk']}%"),
             ("Playouts healthy now", f"{server['healthy_now']} of {server['total_now']}")]
    rows = "".join(f'<tr><td style="padding:6px 10px 6px 0;color:{_MUTED};font-size:12.5px;vertical-align:top;width:34%;">{_esc(name)}</td><td style="padding:6px 0;color:{_TEXT2};font-size:13px;">{_esc(value)}</td></tr>' for name, value in facts)
    return f'<table style="width:100%;border-collapse:collapse;">{rows}</table>'


def _by_day_html(report: dict) -> str:
    if not report["reds"]:
        return _bars([(day["pretty"], day["count"]) for day in report["days"]], _RED, "No red alarms on any day this week. A clean week.")
    return _guarded(lambda: day_columns_html(report), "day-by-day")


PDF_NOTABLE_ROWS = 7                       # the PDF lists this many incidents at most: the longest five and the latest ones
PDF_LONGEST_ROWS = 5
PDF_SHIFT_BARS = 8                         # the PDF's shift timeline draws this many shifts at most
PDF_PEOPLE_ROWS = 5                        # and its people table, and its response chart, this many people


def notable_incidents(report: dict, rows: int = PDF_NOTABLE_ROWS) -> tuple:
    """(the incidents worth a look, how many are not listed). The longest ones that have a recorded length (up to PDF_LONGEST_ROWS), then the latest ones to make `rows`, shown newest first.
    Nothing is judged: they are the ones a reader of a short report would ask about. Everything is still counted in the numbers above."""
    items = report["incidents"]
    chosen = sorted((i for i in items if i["known_s"] is not None), key=lambda i: i["known_s"], reverse=True)[:min(PDF_LONGEST_ROWS, rows)]
    for incident in sorted(items, key=lambda i: i["start"], reverse=True):
        if len(chosen) >= rows:
            break
        if all(incident is not other for other in chosen):
            chosen.append(incident)
    chosen.sort(key=lambda i: i["start"], reverse=True)
    return chosen, len(items) - len(chosen)


def _notable_table_html(report: dict) -> str:
    shown, hidden = notable_incidents(report)
    if not shown:
        return _html_note("No critical incidents this week.", _GREEN)
    table = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">{LOG_HEAD}{"".join(_log_row(i, True) for i in shown)}</table>'
    notes = []
    if hidden:
        notes.append(f"{_plural(hidden, 'more incident')} this week {'is' if hidden == 1 else 'are'} not listed here: every one is in the counts and charts of the first two pages.")
    if any(i["known_s"] is None and not i.get("ongoing") for i in shown):
        notes.append(DASH_NOTE)
    return table + "".join(_html_note(note) for note in notes)


def response_summary_html(report: dict) -> str:
    """How quickly people pressed "I am on it": for each person one bar, the typical time (the middle one of their measured times) and how many presses. Facts only, in name order; a person with
    no press is a row that says so, and a time that could not be measured is never counted as zero."""
    responses = report["responses"]
    if responses is None:
        return _html_note("The staff records could not be read when this report was made.")
    rows = []
    for person in responses["people"][:PDF_PEOPLE_ROWS]:
        times = sorted(ack["after_s"] for ack in person["acks"] if ack["after_s"] is not None)
        rows.append((person["name"], len(person["acks"]), times[len(times) // 2] if times else None))
    if not any(count for _name, count, _typical in rows):
        return _html_note("No one pressed I am on it this week.")
    top = max((typical for _name, _count, typical in rows if typical is not None), default=0)
    body = ""
    for name, count, typical in rows:
        pct = 100 * typical / top if top and typical is not None else 0.0
        presses = f"{count} press" + ("" if count == 1 else "es")
        text = f"typical {fmt_duration(typical)}, {presses}" if typical is not None else (f"{presses}, time not measured" if count else "no press")
        body += (f'<tr data-person="{_esc(name)}"><td width="26%" style="width:26%;padding:4px 8px 4px 0;color:{_TEXT};font-size:12px;font-weight:700;">{_esc(name)}</td>'
                 f'<td width="44%" style="width:44%;padding:4px 0;">{_hbar([("response", "", pct, HOURS_COLOR)] if pct > 0 else [])}</td>'
                 f'<td width="30%" style="width:30%;padding:4px 0 4px 8px;color:{_TEXT2};font-size:11.5px;">{_esc(text)}</td></tr>')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">{body}</table>'
            + _html_note("Time from the red to the press. All bars share one scale. Counts and times only."))


PDF_STYLE = f"""
  @page {{ size: A4; margin: 10mm 11mm 12mm; @bottom-right {{ content: "Page " counter(page) " of " counter(pages); font: 9px sans-serif; color: {_MUTED}; }} }}
  * {{ box-sizing:border-box; }}
  html {{ -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
  body {{ margin:0; background:#ffffff; color:{_TEXT}; font:12px/1.45 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  .page {{ break-after:page; page-break-after:always; }}
  .page:last-child {{ break-after:auto; page-break-after:auto; }}
  .band {{ background:{_NAVY}; color:#ffffff; padding:14px 18px; border-radius:8px; margin:0 0 12px; }}
  .band .eyebrow {{ color:{_ON_NAVY}; font-size:10px; font-weight:700; letter-spacing:.14em; text-transform:uppercase; }}
  .band h1 {{ margin:2px 0 1px; font-size:22px; letter-spacing:-.01em; }}
  .band .when {{ color:{_ON_NAVY}; font-size:11.5px; }}
  h2.pt {{ margin:0 0 10px; color:{_NAVY}; font-size:15px; letter-spacing:.01em; border-bottom:2px solid {_NAVY}; padding-bottom:5px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(4, 1fr); gap:9px; margin:0 0 12px; }}
  .kpi {{ background:{_SOFT}; border:1px solid {_LINE}; border-radius:8px; padding:8px 10px; }}
  .kpi .l {{ color:{_MUTED}; font-size:9.5px; font-weight:700; letter-spacing:.07em; text-transform:uppercase; }}
  .kpi .v {{ font-size:21px; font-weight:700; line-height:1.15; }}
  .kpi .n {{ color:{_MUTED}; font-size:10px; }}
  .two {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
  .card {{ border:1px solid {_LINE}; border-radius:8px; padding:9px 12px 10px; margin:0 0 12px; break-inside:avoid; }}
  .card h3 {{ margin:0 0 7px; color:{_NAVY}; font-size:10.5px; letter-spacing:.09em; text-transform:uppercase; }}
  ul.said {{ margin:0 0 4px; padding-left:18px; }}
  ul.said li {{ margin:0 0 4px; color:{_TEXT2}; font-size:12px; }}
"""


def playout_bars_html(report: dict) -> str:
    """The six playouts on paper: a coloured bar for the incidents of each (a quiet playout is a row at zero, not a missing row) and, beside the count, the time at critical where a stop was
    recorded. Compact: six short rows."""
    counts = {p: 0 for p in PLAYOUTS}
    for incident in report["incidents"]:
        if incident["playout"] in counts:
            counts[incident["playout"]] += 1
    top = max(counts.values(), default=0)
    body = ""
    for playout in PLAYOUTS:
        known = known_time([i for i in report["incidents"] if i["playout"] == playout])
        pct = 100 * counts[playout] / top if top else 0.0
        right = f'<b>{counts[playout]}</b>' + (f' <span style="color:{_MUTED};">&middot; {_esc(fmt_duration(known))}</span>' if known else "")
        body += (f'<tr data-playout="{_esc(playout)}"><td width="38%" style="width:38%;padding:4px 8px 4px 0;color:{_TEXT2};font-size:11.5px;">{_esc(label_of(playout))}</td>'
                 f'<td width="34%" style="width:34%;padding:4px 0;">{_hbar([("incidents", playout, pct, PLAYOUT_COLORS[playout])] if pct > 0 else [])}</td>'
                 f'<td width="28%" style="width:28%;padding:4px 0 4px 8px;color:{_TEXT};font-size:11.5px;">{right}</td></tr>')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">{body}</table>'
            + _html_note("Beside each count: the time at critical, where a stop was recorded."))


def _pdf_kpis(report: dict) -> str:
    tiles = "".join(f'<div class="kpi"><div class="l">{_esc(label)}</div><div class="v" style="color:{color};">{_esc(value)}</div><div class="n">{_esc(note)}</div></div>'
                    for label, value, note, color in kpis(report))
    return f'<div class="kpis">{tiles}</div>'


def _chart_card(title: str, chart: str, body: str) -> str:
    return f'<div class="card" data-chart="{chart}"><h3>{_esc(title)}</h3>{body}</div>'


def _pdf_how_to_read(report: dict) -> str:
    """Three short notes at the foot of the last page, small and without a card: they matter, but a page of them would push the report past three pages."""
    items = [
        "An incident is the red alarms of one playout less than 10 minutes apart. Six playouts run on four machines (MAIN and BACKUP-SERVER each run a USA and a Caribbean playout).",
        "Stopped and Length come from the moment the watchdog recorded each alarm ending (since 16 Nov 2026); a dash (-) is shown where none was recorded and is never counted as zero.",
        '"On shift" means the person pressed Start shift. The report prints facts and draws no conclusion from them. Shift times are Abuja time (WAT); everything else is New York time.',
    ]
    return "".join(f'<div style="color:{_MUTED};font-size:10.5px;line-height:1.4;margin:0 0 4px;">{_esc(text)}</div>' for text in items)


def render_pdf_page(report: dict) -> str:
    """The full report as ONE web page laid out for paper, which the browser on Core prints to the PDF that is mailed: three A4 pages. Page 1 is the week in charts (what went red, by playout,
    by day), page 2 is who was on shift and when (the week heat map, the shift timeline, the people), page 3 is the few incidents worth a look, how quickly people responded and how to read it.
    Every list is capped, so a bad week cannot make it longer. Nothing here needs a screen: no folding, no script, no button."""
    count = len(report["incidents"])
    by_playout_counts = {p: 0 for p in PLAYOUTS}
    for incident in report["incidents"]:
        if incident["playout"] in by_playout_counts:
            by_playout_counts[incident["playout"]] += 1
    causes = _bars([(_esc(row["label"]), row["incidents"]) for row in report["cause_table"]], _RED, "No critical incidents this week.")
    where = _guarded(lambda: playout_bars_html(report), "by-playout")
    by_day = _by_day_html(report)
    said = "".join(f'<li>{_esc(line)}</li>' for line in summary_sentences(report)[1:])
    shifts_known = report["staff"] is not None and bool(report["staff"]["shifts"])
    gantt = _guarded(lambda: shift_gantt_html(report, PDF_SHIFT_BARS, wide=True), "shift-timeline") if shifts_known else ""
    people = _guarded(lambda: shifts_table_html(report, PDF_PEOPLE_ROWS, brief=True), "shifts")
    page_one = (f'<section class="page" id="page-1"><header class="band"><div class="eyebrow">Station &middot; Weekly report</div><h1>Broadcast Playout Report</h1>'
                f'<div class="when">{_title_block(report)}</div></header>'
                f'<h2 class="pt">The week in one page</h2>{_status_html(report)}{_pdf_kpis(report)}'
                f'<div class="two">{_chart_card("What went red, by cause", "cause", causes)}{_chart_card("Each playout", "playout", where)}</div>'
                f'{_chart_card("Incidents by day", "day", by_day)}<ul class="said">{said}</ul></section>')
    page_two = (f'<section class="page" id="page-2"><h2 class="pt">Who was on shift, and when</h2>'
                f'{_chart_card("The week at a glance", "week", _guarded(lambda: grid_html(report, wide=True), "week-grid"))}'
                f'{_chart_card("Every shift on one time axis", "shifts", gantt or _html_note("No shifts to draw."))}'
                f'{_chart_card("The people", "people", people)}</section>')
    page_three = (f'<section class="page" id="page-3"><h2 class="pt">Incidents worth a look</h2>'
                  f'{_chart_card("The longest and the latest", "incidents", _notable_table_html(report))}'
                  f'{_chart_card("How quickly people pressed I am on it", "response", response_summary_html(report))}'
                  f'<div data-chart="notes" style="margin-top:6px;">{_pdf_how_to_read(report)}</div>'
                  f'<div style="color:{_MUTED};font-size:10.5px;margin-top:4px;">Clarix Broadcast Watchdog &middot; Station &middot; live status: {DASHBOARD_URL}</div></section>')
    return f"""\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="light">
<meta name="robots" content="noindex, nofollow">
<title>Station weekly playout report {local_day(report['since'], '%Y-%m-%d')} to {local_day(report['until'], '%Y-%m-%d')}</title>
<style>{PDF_STYLE}</style>
</head>
<body>
{page_one}
{page_two}
{page_three}
</body></html>"""


def render_html(report: dict) -> str:
    """The long DETAIL page: every section, folding, for looking into a week on a computer (`weekly_report.py --save-to=FOLDER` writes it). It is no longer mailed (his words, 2026-11-16: "no
    need for the attached html"); the mail carries the PDF of render_pdf_page. The long sections fold; the headline, the numbers, what went red and the week at a glance start open."""
    count, before = len(report["incidents"]), report["incidents_before_count"]
    duty = report["staff"]
    server = report["server"]
    where = f"{report['playouts_hit']} of {len(PLAYOUTS)} playouts"
    sections = [
        _section("What went red, grouped", _guarded(lambda: cause_table_html(report, full=True), "cause"), True, f"{_plural(count, 'incident')}, {where}"),
        _section("The week at a glance", _guarded(lambda: grid_html(report, titles=True), "week-grid"), True, "incidents and shift cover, hour by hour"),
        _section("Shifts: who was on, for how long", _guarded(lambda: shifts_table_html(report), "shifts"), True,
                 "no shifts recorded" if duty is not None and not duty["shifts"] else ("not known" if duty is None else f"{_plural(len(duty['shifts']), 'shift')}, {_people(len(duty['people']))}")),
        _section("Every shift on one time axis", _guarded(lambda: shift_gantt_html(report), "shift-timeline") or _html_note("No shifts to draw."), False, "start, finish and length of each shift (Abuja time)"),
        _section("Each playout on its own", _guarded(lambda: by_playout_html(report), "by-playout"), False, "six playouts, incidents and time at critical"),
        _section("Red alarms by day", _by_day_html(report), False, f"{_plural(len(report['reds']), 'alarm')} in the week"),
        _section("Who was on shift when each red began", shift_reds_html(report), False, "name lists, facts only"),
        _section("Red alarms during each person's shift", shift_people_html(report["shift_reds"]), False, "counts by person"),
        _section("How the failures were responded to", responses_html(report["responses"]), False, "I am on it and Done, with times"),
        _section("People on duty (Abuja time, WAT)", staff_html(report["staff"]), False, "every shift with start and finish"),
        _section("The six playouts right now", playouts_now_html(server), False, "state when this report was made"),
        _section("The watchdog itself", _watchdog_html(report), False, "uptime, standby, load"),
        _section("How to read this report", _how_to_read(report), False, "definitions and limits"),
    ]
    if report["machine_wide"]:
        wide = "".join(f'<li style="margin:0 0 4px;">{_esc(local_time(w["when"].isoformat()))} &middot; {_esc(w["source"])}: {_esc(w["cause"])} ({_esc(" and ".join(w["players"]))})</li>' for w in report["machine_wide"])
        sections.insert(5, _section("Machine-wide events", f'{_html_note("A machine-wide event is one where both players of one PC went red for the same reason within 2 minutes; each player still counts its own.")}<ul style="margin:6px 0 0;padding-left:18px;color:{_TEXT2};font-size:13px;">{wide}</ul>', False,
                                    f"{len(report['machine_wide'])} event(s)"))
    overview = "".join(f'<li style="margin:0 0 6px;color:{_TEXT2};font-size:14.5px;line-height:1.5;">{_esc(line)}</li>' for line in summary_sentences(report)[1:])
    return f"""\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="robots" content="noindex, nofollow">
<title>Station weekly playout report {local_day(report['since'], '%Y-%m-%d')} to {local_day(report['until'], '%Y-%m-%d')}</title>
<style>{FULL_STYLE}</style>
</head>
<body>
<main class="sheet">
  <header class="band">
    <div class="eyebrow">Station &middot; Weekly report</div>
    <h1>Broadcast Playout Report</h1>
    <div class="when">{_title_block(report)}</div>
  </header>
  <div class="pad">{_status_html(report)}</div>
  <div class="kpis">{_kpi_grid(report)}</div>
  <div class="pad"><ul style="margin:0;padding-left:18px;">{overview}</ul></div>
  <div class="tools"><button id="expand" type="button">Open every section</button><button id="collapse" type="button">Close every section</button><span class="hint">Print or save as PDF from your browser: every section is included.</span></div>
  {"".join(sections)}
  <footer style="padding:16px 30px 22px;border-top:1px solid {_LINE};color:{_MUTED};font-size:12px;">Clarix Broadcast Watchdog &middot; Station &middot; live status: {DASHBOARD_URL}</footer>
</main>
<script>{FULL_SCRIPT}</script>
</body></html>"""


def summary_text(report: dict, has_pdf: bool = False) -> str:
    """The plain-text twin of the SHORT mail, for readers and mail apps that show no HTML: the headline, the four numbers, what went red grouped and the people on shift. About a screenful."""
    since, until = report["since"], report["until"]
    word, _color, _sentence = status_of(report)
    lines = ["Station Weekly Broadcast Playout Report", f"{local_day(since, '%Y-%m-%d')} to {local_day(until, '%Y-%m-%d')} ({zone_label()})", "", word, ""]
    lines += [f"{line}" for line in summary_sentences(report)]
    lines += ["", "THE FOUR NUMBERS"] + [f"  {label}: {value} ({note})" for label, value, note, _c in kpis(report)]
    lines += ["", "WHAT WENT RED, GROUPED"]
    if report["cause_table"]:
        for row in report["cause_table"]:
            lines.append(f"  {row['label']}: {_plural(row['incidents'], 'incident')} on {', '.join(label_of(p) for p in row['playouts'])}")
    else:
        lines.append("  none")
    lines += ["", "SHIFTS"]
    duty = report["staff"]
    if duty is None:
        lines.append("  The staff records could not be read.")
    elif not duty["shifts"]:
        lines.append("  No one started a shift this week.")
    else:
        lines += [f"  {_plain(p['name'])}: {_plural(p['shifts'], 'shift')}, {fmt_duration(p['seconds'])} on shift, longest {fmt_duration(p['longest_s'])}" for p in report["shift_reds"]["people"][:EMAIL_PEOPLE_ROWS]]
    attached = ["", "The full report is attached as a PDF (three pages, it opens on any phone): charts of the week, who was on shift and when, and the incidents worth a look."] if has_pdf else []
    lines += attached + ["", f"Live dashboard: {DASHBOARD_URL}"]
    return "\n".join(lines)
