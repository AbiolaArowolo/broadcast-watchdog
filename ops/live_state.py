"""One read-only call that says what the Watchdog shows RIGHT NOW: one line per playout, plus the alarm events of the last hour.

Why it exists: the Freshness Rule (global CLAUDE.md, 2026-12-08). Any project fact older than 5 minutes is unverified, so a report re-reads the live state
first. This makes that re-read one call (about 15 s, about 12 lines) instead of an investigation.

Usage:  python ops/live_state.py              Core, the listener the team sees
        python ops/live_state.py --standby    the standby as well

It reads the listener's own /status from inside its container; the token is read there and never printed. It prints no maintenance "by" name and changes
nothing. Exit 0 when the state was read, 1 when it could not be read (that is UNKNOWN, never "fine").
"""
import inspect
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

OPS_DIR = Path(__file__).resolve().parent
ALARM_WINDOW_SECONDS = 3600
PLAYING_CHARS = 48


def compact(status: dict) -> dict:
    """The few fields a report needs, cut from the listener's /status. This exact function also runs inside Core's container (sent as source text), so the
    tests here check the code that runs there. It never copies a maintenance "by" name, a token, or a whole payload."""
    import json  # noqa: F811 -- needed when this function runs on its own inside the container
    alarm_types = ("endpoint_critical", "endpoint_recovered", "alert_reset", "maintenance_on", "maintenance_off")
    payloads = {}
    for source in status.get("sources") or []:
        try:
            payloads[source.get("source_id") or source.get("id")] = json.loads(source.get("last_payload_json") or "{}")
        except ValueError:
            payloads[source.get("source_id") or source.get("id")] = {}
    rows = []
    for endpoint in status.get("endpoints") or []:
        payload = payloads.get(endpoint.get("source_id"))
        payload = payload if isinstance(payload, dict) else {}
        playing = payload.get("current_item")
        if endpoint.get("kind") == "feed":
            playing = None
            for instance in payload.get("instances") or []:
                if isinstance(instance, dict) and instance.get("feed") == endpoint.get("feed"):
                    playing = (instance.get("now_playing") or {}).get("filename")
                    break
        rows.append({
            "id": endpoint.get("endpoint_id"),
            "level": endpoint.get("status_level"),
            "label": endpoint.get("status_label"),
            "cause": endpoint.get("root_cause"),
            "held": endpoint.get("held") is True,
            "maintenance": bool(endpoint.get("maintenance")),
            "last_seen": endpoint.get("last_seen_utc"),
            "playing": playing if isinstance(playing, str) else None,
        })
    alarms = []
    for event in status.get("recent_events") or []:
        if event.get("event_type") not in alarm_types:
            continue
        detail = event.get("detail")
        if isinstance(detail, str):
            try:
                detail = json.loads(detail or "{}")
            except ValueError:
                detail = {}
        detail = detail if isinstance(detail, dict) else {}
        alarms.append({"time": event.get("timestamp_utc"), "type": event.get("event_type"),
                       "endpoint": detail.get("endpoint") or event.get("source_id"), "cause": detail.get("root_cause")})
    return {"read_utc": (status.get("clock") or {}).get("server_time_utc"), "endpoints": rows, "alarms": alarms}


def _parse_utc(text) -> Optional[datetime]:
    if not isinstance(text, str) or not text:
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def format_report(snapshot: dict, where: str) -> list:
    """The lines to print. A missing or odd value is shown as unknown, never as fine."""
    read = _parse_utc(snapshot.get("read_utc"))
    stamp = read.strftime("%Y-%m-%d %H:%M:%S UTC") if read else "at an UNKNOWN time"
    lines = [f"{where} live state, read {stamp}"]
    for row in snapshot.get("endpoints") or []:
        seen = _parse_utc(row.get("last_seen"))
        age = f"seen {max(0, int((read - seen).total_seconds()))}s ago" if (seen and read) else "seen: never or unknown"
        state = f"{row.get('level') or 'UNKNOWN'} {row.get('label') or ''}".strip()
        if row.get("held"):
            state += " (HELD)"
        if row.get("cause") and row.get("cause") != "Normal":
            state += f" - {row['cause']}"
        if row.get("maintenance"):
            state += " | IN MAINTENANCE"
        playing = (row.get("playing") or "-")[:PLAYING_CHARS]
        lines.append(f"  {str(row.get('id')):<17}{state} | {age} | {playing}")
    recent = [a for a in snapshot.get("alarms") or []
              if read and _parse_utc(a.get("time")) and (read - _parse_utc(a["time"])).total_seconds() <= ALARM_WINDOW_SECONDS]
    if not recent:
        lines.append("  alarm and maintenance events in the last hour: none")
    for alarm in recent:
        cause = f" ({alarm['cause']})" if alarm.get("cause") else ""
        lines.append(f"  {_parse_utc(alarm['time']).strftime('%H:%M:%S')} {alarm.get('type')} {alarm.get('endpoint')}{cause}")
    return lines


CORE_HELPER = '''
import subprocess, sys
r = subprocess.run(["docker", "exec", "clarix-watchdog-listener", "python", "-c", CODE], capture_output=True, text=True, timeout=60)
print("=====SNAPSHOT=====")
print(r.stdout.strip())
if r.returncode != 0:
    print("=====ERROR=====")
    print(r.stderr.strip()[-600:])
'''

CONTAINER_CODE = (
    "import json, os, urllib.request\n"
    + inspect.getsource(compact)
    + "req = urllib.request.Request('http://127.0.0.1:8420/status', headers={'X-Watchdog-Token': os.environ.get('WATCHDOG_SHARED_TOKEN', '')})\n"
    + "print(json.dumps(compact(json.load(urllib.request.urlopen(req, timeout=20)))))\n"
)


def read_core() -> Optional[dict]:
    """Core's snapshot, or None when it could not be read. Uses ops/run_on_core.py (paramiko, never the ssh CLI)."""
    with tempfile.TemporaryDirectory() as folder:
        helper = Path(folder) / "live_state_helper.py"
        output = Path(folder) / "live_state_out.txt"
        helper.write_text("CODE = " + repr(CONTAINER_CODE) + "\n" + CORE_HELPER, encoding="utf-8")
        subprocess.run([sys.executable, str(OPS_DIR / "run_on_core.py"), str(helper), str(output)], capture_output=True, text=True, timeout=180)
        text = output.read_text(encoding="utf-8") if output.exists() else ""
    if "=====SNAPSHOT=====" not in text or "=====ERROR=====" in text:
        return None
    body = text.split("=====SNAPSHOT=====", 1)[1].split("---STDERR---", 1)[0].strip()
    try:
        return json.loads(body)
    except ValueError:
        return None


def read_standby() -> Optional[dict]:
    sys.path.insert(0, r"C:\ops\tools\scripts")
    sys.path.insert(0, str(OPS_DIR))
    import edge_host
    vps = edge_host.connect_edge()
    if vps is None:
        return None
    try:
        status = vps.listener_status()
    finally:
        vps.close()
    return compact(status) if status else None


def main(argv) -> int:
    worked = True
    for where, reader in [("Core", read_core)] + ([("Standby", read_standby)] if "--standby" in argv else []):
        snapshot = reader()
        if snapshot is None:
            print(f"{where}: UNKNOWN, the live state could not be read (do not report its state as current)")
            worked = False
            continue
        print("\n".join(format_report(snapshot, where)))
    return 0 if worked else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
