# File:         maintenance.py
# Purpose:      Maintenance mode for ONE playout (his request, 2026-11-22): while a playout is in maintenance it raises no critical alarm, no siren, no e-mail or phone alert and no staff failure, and its tile
#               says "Maintenance". Only the super user switches it, from the control centre, one playout at a time; it STAYS ON until he switches it off (his choice: no timer).
#               This file holds the pure rules: a switch (idempotent), the merge of the two nodes' records (the later change wins, so both nodes end up agreeing), the status a playout in
#               maintenance shows, and what the page may be told.
# Inputs:       The stored records (one per playout that was ever switched), the playout ids that exist, a name and a timezone-aware time handed in by the caller.
# Outputs:      New records (nothing is changed in place), the event to log (or None), the status dict the endpoint shows, and the small public view.
# Dependencies: Python standard library only. No database, network or clock of its own: main.py feeds it and acts on what it says (the same shape as control.py).
"""Why it is shaped like this (plain words).

A playout in maintenance is not "healthy": it is deliberately not watched. So it gets its OWN level, "maintenance", which is neither healthy nor critical. Every alarm path in the listener fires on
critical, so a playout at this level raises nothing, and when maintenance ends the level is worked out again from the real signals: a playout that is still faulty alarms at once.

Two nodes (Core and the standby) both judge playouts, so both must know. A switch is applied where it was pressed and relayed to the other node; every record carries the time it was last changed and
the two nodes keep the later one, so a relay that was missed is repaired by the next exchange and they cannot disagree for long.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

LEVEL = "maintenance"
LABEL = "Maintenance"
ROOT_CAUSE = "Maintenance mode"
EVENT_ON = "maintenance_on"
EVENT_OFF = "maintenance_off"
EVENT_TYPES = (EVENT_ON, EVENT_OFF)
MAX_NAME_CHARS = 60
DEFAULT_NAME = "super user"


def clean_name(text: Any) -> str:
    """Who switched it, as plain text: no control characters, spaces collapsed, at most 60 characters. Anything unusable is "super user". An e-mail address is NEVER kept (2026-11-23: the
    super user's sign-in name is his address, and it showed on the public dashboard); the super user is the only person who can switch it, so "super user" says all there is to say."""
    if not isinstance(text, str):
        return DEFAULT_NAME
    kept = "".join(ch if ch.isprintable() else " " for ch in text)
    kept = " ".join(kept.split())[:MAX_NAME_CHARS].strip()
    if "@" in kept:
        return DEFAULT_NAME
    return kept or DEFAULT_NAME


def scrub_event_detail(detail: Any) -> Any:
    """A stored maintenance event's detail text with its "by" made safe (an event written before 2026-11-23 holds the super user's address). Anything that is not a JSON object is returned as it is."""
    if not isinstance(detail, str):
        return detail
    try:
        parsed = json.loads(detail)
    except ValueError:
        return detail
    if not isinstance(parsed, dict) or "by" not in parsed:
        return detail
    parsed["by"] = clean_name(parsed.get("by"))
    return json.dumps(parsed)


def parse_time(text: Any) -> Optional[datetime]:
    """An ISO time as an aware UTC datetime, or None when it is not one."""
    if not isinstance(text, str) or not text or len(text) > 64:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


def _require_aware(moment: Any) -> datetime:
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise ValueError("the time must be a timezone-aware datetime")
    return moment.astimezone(timezone.utc)


def is_on(records: Mapping[str, Mapping[str, Any]], endpoint_id: str) -> bool:
    record = records.get(endpoint_id)
    return bool(record and record.get("on") is True)


def change(records: Mapping[str, Mapping[str, Any]], endpoint_id: str, on: bool, by: Any, now: datetime) -> Tuple[Dict[str, Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Switches one playout. Returns (the new records, the event to log). Switching to the state it is already in changes nothing and logs nothing (a second press, or a relay of a
    press this node already applied). Switching off keeps when it began, so the end event can say how long it lasted."""
    when = _require_aware(now).isoformat()
    current = records.get(endpoint_id) or {}
    if (current.get("on") is True) == bool(on):
        return {key: dict(value) for key, value in records.items()}, None
    name = clean_name(by)
    since = when if on else current.get("since")
    record = {"on": bool(on), "since": since, "by": name, "changed": when}
    new = {key: dict(value) for key, value in records.items()}
    new[endpoint_id] = record
    event: Dict[str, Any] = {"type": EVENT_ON if on else EVENT_OFF, "endpoint_id": endpoint_id, "by": name, "at": when}
    if not on:
        began, ended = parse_time(since), parse_time(when)
        if began and ended:
            event["minutes"] = max(0, int((ended - began).total_seconds() // 60))
        event["since"] = since
    return new, event


def _valid_record(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("on"), bool):
        return None
    changed = parse_time(raw.get("changed"))
    if changed is None:
        return None
    since = raw.get("since")
    if since is not None and parse_time(since) is None:
        return None
    if raw["on"] and since is None:
        return None
    return {"on": raw["on"], "since": since, "by": clean_name(raw.get("by")), "changed": changed.isoformat()}


def merge(mine: Mapping[str, Mapping[str, Any]], theirs: Any, known_ids) -> Tuple[Dict[str, Dict[str, Any]], list]:
    """The records after adopting the other node's. For each known playout the record changed LATER wins; one that is not well formed, or names a playout that does not exist, is ignored
    (it never raises: the other node is an outside input). Returns (the merged records, the ids whose record this node just took from the other)."""
    merged = {key: dict(value) for key, value in mine.items()}
    adopted = []
    if not isinstance(theirs, Mapping):
        return merged, adopted
    for endpoint_id in known_ids:
        record = _valid_record(theirs.get(endpoint_id))
        if record is None:
            continue
        ours = merged.get(endpoint_id)
        ours_changed = parse_time(ours.get("changed")) if ours else None
        if ours is None or ours_changed is None or parse_time(record["changed"]) > ours_changed:      # a tie keeps this node's own record, so nothing flaps
            merged[endpoint_id] = record
            if ours is None or bool(ours.get("on")) != record["on"]:
                adopted.append(endpoint_id)
    return merged, adopted


def status(record: Mapping[str, Any], display_name: str) -> Dict[str, Any]:
    """The status a playout in maintenance shows. It is not a fault, so it is not critical and sends nothing."""
    since = parse_time(record.get("since"))
    when = since.strftime("%Y-%m-%d %H:%M UTC") if since else "an unknown time"
    return {"level": LEVEL, "label": LABEL, "root_cause": ROOT_CAUSE,
            "detail": f"{display_name} is in maintenance since {when}. Its alarms are off until the super user switches maintenance off.",
            "email_eligible": False}


def public_view(records: Mapping[str, Mapping[str, Any]], known_ids) -> Dict[str, Dict[str, Any]]:
    """What the page is told: only the playouts that are in maintenance now, with when and by whom. Nothing else about the records leaves the node."""
    return {endpoint_id: {"since": records[endpoint_id].get("since"), "by": clean_name(records[endpoint_id].get("by"))} for endpoint_id in known_ids if is_on(records, endpoint_id)}


def panel_rows(records: Mapping[str, Mapping[str, Any]], endpoints) -> list:
    """One row per playout for the control panel: its id, its name, whether it is in maintenance, since when and by whom."""
    rows = []
    for endpoint in endpoints:
        on = is_on(records, endpoint["endpoint_id"])
        record = records.get(endpoint["endpoint_id"]) or {}
        rows.append({"endpoint_id": endpoint["endpoint_id"], "name": endpoint["display_name"], "on": on, "since": record.get("since") if on else None, "by": clean_name(record.get("by")) if on else None})
    return rows
