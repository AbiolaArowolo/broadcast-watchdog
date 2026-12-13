# File:         zowie_fixtures.py
# Purpose:      Makes the test fixtures for the ZowieBox card (the unpublished design notes) from a HAR file the owner captured in his browser (2026-12-08): one real reply for each read the card
#               makes, MASKED, written to ops/zowie_status_fixtures/replies.json. The HAR itself holds a session id, the NDI license key, the hotspot password and the SRT passphrase, so it is
#               never copied into the repository; only what this script writes is, and the script refuses to write anything that still looks like a secret.
# Inputs:       The HAR path (argument), the list of reads in app.zowie_feed.READS.
# Outputs:      ops/zowie_status_fixtures/replies.json (read name -> the masked reply). Prints only counts and names, never a value.
# Dependencies: Python standard library and the listener's zowie_feed module.
"""Run:  python ops/zowie_fixtures.py "C:\\ops\\captures\\192.168.7.165.har"

Masking, in order: (1) every key whose name looks like a secret or an identity (key, license, psk, pass, streamid, SN, serial, chipid, mac, uuid, token) is DROPPED, not blanked, so a test can
never pass because of a value that was hidden; (2) every IPv4 address in any text is replaced by a documentation address (198.51.100.x, one for each distinct address; multicast kept);
(3) the device's serial number digits inside its names are replaced; (4) the whole result is scanned and the script stops with an error if any of the above is still present.
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core-listener"))
from app import zowie_feed  # noqa: E402

OUT = HERE / "zowie_status_fixtures" / "replies.json"
SECRET_KEY = re.compile(r"key|licen[cs]e|psk|pass|streamid|^sn$|serial|chipid|mac|uuid|token|secret|cookie", re.I)
IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
VERSION_KEY = re.compile(r"version", re.I)
SERIAL_DIGITS = re.compile(r"\b\d{5}\b|(?<=-)\d{5}\b")
LONG_BLOB = re.compile(r"[A-Za-z0-9+/=_-]{60,}")


class Masker:
    def __init__(self):
        self.addresses = {}

    def address(self, match) -> str:
        text = match.group(0)
        first = int(match.group(1))
        if 224 <= first <= 239 or text.startswith("255.") or text == "0.0.0.0":
            return text                                   # multicast groups and masks are not identities
        return self.addresses.setdefault(text, f"198.51.100.{len(self.addresses) + 1}")

    def text(self, value: str) -> str:
        return SERIAL_DIGITS.sub("00000", IPV4.sub(self.address, value))

    def walk(self, node, key=""):
        if isinstance(node, dict):
            return {name: self.walk(value, name) for name, value in node.items() if not SECRET_KEY.search(name)}
        if isinstance(node, list):
            return [self.walk(value, key) for value in node]
        if isinstance(node, str):
            return node if VERSION_KEY.search(key) else self.text(node)       # "2.0.0.57" is a firmware version, not an address
        return node


def addresses_in(node, key="") -> set:
    """Every real IPv4 address in the reply's text values (not in version fields, not multicast, not masks)."""
    found = set()
    if isinstance(node, dict):
        for name, value in node.items():
            found |= addresses_in(value, name)
    elif isinstance(node, list):
        for value in node:
            found |= addresses_in(value, key)
    elif isinstance(node, str) and not VERSION_KEY.search(key):
        found = {m.group(0) for m in IPV4.finditer(node) if not (224 <= int(m.group(1)) <= 239) and not m.group(0).startswith("255.") and m.group(0) != "0.0.0.0"}
    return found


def leftovers(masked_text: str, serial: str, addresses: list) -> list:
    """What is still in the masked text that must not be: a distinct real address, the serial digits, or a long opaque blob (a key). Names only."""
    found = []
    for address in addresses:
        if address in masked_text:
            found.append("a real address")
    if serial and serial in masked_text:
        found.append("the serial digits")
    if LONG_BLOB.search(masked_text):
        found.append("a long opaque value")
    if re.search(r'"(?:' + SECRET_KEY.pattern + r')"', masked_text, re.I):
        found.append("a secret-looking key")
    return found


def build(har_path: Path) -> dict:
    har = json.loads(har_path.read_text(encoding="utf-8"))
    wanted = {(item.path, item.json()): item.name for item in zowie_feed.READS}
    replies, real_addresses, serial = {}, set(), ""
    for entry in har["log"]["entries"]:
        request = entry["request"]
        if request["method"] != "POST":
            continue
        key = (urlparse(request["url"]).path, (request.get("postData") or {}).get("text", ""))
        name = wanted.get(key)
        text = entry["response"]["content"].get("text")
        if not name or name in replies or not text:
            continue
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if str(parsed.get("status")) != zowie_feed.STATUS_OK:
            continue
        replies[name] = parsed
        real_addresses |= addresses_in(parsed)
        found = re.search(r'"SN"\s*:\s*"?(\d+)', text)
        serial = found.group(1) if found else serial
    masker = Masker()
    masked = {name: masker.walk(reply) for name, reply in replies.items()}
    problems = leftovers(json.dumps(masked), serial, sorted(real_addresses))
    if problems:
        raise SystemExit("REFUSED: the masked fixtures still hold " + ", ".join(sorted(set(problems))) + ". Nothing was written.")
    return masked


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: python ops/zowie_fixtures.py <path to the HAR>")
        return 2
    masked = build(Path(argv[1]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(masked, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    missing = [name for name in zowie_feed.READ_NAMES if name not in masked]
    print(f"wrote {len(masked)} masked replies to {OUT.name}; not in the capture: {', '.join(missing) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
