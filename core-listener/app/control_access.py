# File:         control_access.py
# Purpose:      Who may use the listener while access is OFF: the control key, the short-lived browser session, the request gate, and the page users see.
# Inputs:       A configured key and an offered one, a session token, a request's method and path, and a timezone-aware time handed in by the caller.
# Outputs:      yes/no answers, a signed session token, one of three gate decisions (allow / page / data), and the self-contained "unavailable" page.
# Dependencies: Python standard library only. No network, no clock of its own (same shape as standby.py and control.py).
"""Why this file is shaped the way it is (plain words).

While access is OFF, a user must see only a branded message, yet the system itself must keep working: studios keep posting heartbeats, the other node keeps probing
/health, and the super user keeps a way in. So every request gets one of three answers:

    ALLOW  the request goes on to its normal handler (which still checks its own key),
    PAGE   an HTML 503 with the branded page (only for the two dashboard pages),
    DATA   a JSON 503 (everything else, including every path nobody has heard of).

The rule for the unknown is deliberate: while OFF, a path that is not on the short allow-list is CLOSED. A new route added later cannot leak data by being forgotten.

# LEARN: allow-list, not deny-list. A deny-list ("block /status and /stream") fails open the day someone adds /export. An allow-list fails closed.
"""
from __future__ import annotations

import hashlib
import hmac
import html as _html
import re
from datetime import datetime
from typing import Optional

from app import brand, encoder_pages, finished_view, glass, incident_view, matrix_pages

ALLOW = "allow"
PAGE = "page"
DATA = "data"

MIN_KEY_CHARS = 24
MIN_SESSION_SECONDS = 60
MAX_SESSION_SECONDS = 86400
CONTACT_URL = "https://corp.example"
SUPPORT_EMAIL = "support@corp.example"
OFF_TEXT = ("This monitoring service is temporarily unavailable. To find out more, or to have access restored, please contact ClarixTech.")

_SESSION_VERSION = "v1"
_EXPIRY = re.compile(r"[0-9]{1,12}")
_MAC = re.compile(r"[0-9a-f]{64}")


# ---- The control key ----------------------------------------------------------------------------------------------------------------------------
def key_matches(configured, offered) -> bool:
    """True only when both are non-empty text and equal. An UNSET key opens nothing (even an empty offer): a missing setting must never be a master key.
    Compared in constant time on bytes, so the time taken does not reveal how much of a guess was right (and a non-ASCII guess is a miss, not a crash)."""
    if not isinstance(configured, str) or not configured.strip() or not isinstance(offered, str) or not offered:
        return False
    return hmac.compare_digest(configured.encode("utf-8"), offered.encode("utf-8"))


def control_key_problem(key, other_secrets) -> Optional[str]:
    """None when the key is fine or simply not set (the feature is off); else one plain sentence that never contains the key."""
    if not isinstance(key, str) or not key.strip():
        return None
    if len(key) < MIN_KEY_CHARS:
        return f"the control key must be at least {MIN_KEY_CHARS} characters long"
    if any(isinstance(other, str) and other and hmac.compare_digest(key.encode("utf-8"), other.encode("utf-8")) for other in (other_secrets or ())):
        return "the control key must be different from every other key"
    return None


# ---- The browser session ------------------------------------------------------------------------------------------------------------------------
def _signing_key(secret: str) -> bytes:
    """Derived from the control key with a label, so the session signature can never be confused with anything else made from the same key.
    Rotating the control key changes this, which ends every open session at once."""
    return hmac.new(secret.encode("utf-8"), b"clarix-control-session-v1", hashlib.sha256).digest()


_GENERATION = re.compile(r"[0-9a-f]{0,64}")


def _sign(secret: str, expiry: int, generation: str = "") -> str:
    """The signature covers the expiry AND the session generation. The generation is a value the server can change at any time (a log out, a new password): every token signed
    under the old one then stops verifying at once, which is how a stolen cookie is ended without keeping a list of sessions."""
    return hmac.new(_signing_key(secret), f"{_SESSION_VERSION}.{expiry}.{generation}".encode("ascii"), hashlib.sha256).hexdigest()


def _aware(moment) -> bool:
    return isinstance(moment, datetime) and moment.tzinfo is not None


def issue_session(secret: str, now: datetime, ttl_seconds: int = 3600, generation: str = "") -> str:
    """A signed token `v1.<expiry>.<signature>` for a cookie. It carries no secret and no name, only when it ends; nothing is stored on the server."""
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("a session needs a control key to be signed with")
    if not _aware(now):
        raise ValueError("now must be a timezone-aware datetime")
    if not MIN_SESSION_SECONDS <= int(ttl_seconds) <= MAX_SESSION_SECONDS:
        raise ValueError(f"a session lasts between {MIN_SESSION_SECONDS} and {MAX_SESSION_SECONDS} seconds")
    if not isinstance(generation, str) or not _GENERATION.fullmatch(generation):
        raise ValueError("the session generation must be lowercase hex")
    expiry = int(now.timestamp()) + int(ttl_seconds)
    return f"{_SESSION_VERSION}.{expiry}.{_sign(secret, expiry, generation)}"


def verify_session(secret, token, now, generation: str = "") -> bool:
    """True only for an unexpired token signed with THIS control key. Anything else, including rubbish of any type, is False and never raises."""
    if not isinstance(secret, str) or not secret.strip() or not isinstance(token, str) or not _aware(now):
        return False
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _SESSION_VERSION or not _EXPIRY.fullmatch(parts[1]) or not _MAC.fullmatch(parts[2]):
        return False
    expiry = int(parts[1])
    if not isinstance(generation, str) or not _GENERATION.fullmatch(generation):
        return False
    if not hmac.compare_digest(parts[2].encode("ascii"), _sign(secret, expiry, generation).encode("ascii")):
        return False
    return int(now.timestamp()) < expiry


# ---- The office PC's door pass ------------------------------------------------------------------------------------------------------------------
# A browser that showed a listed certificate at the standby's staff door is handed a pass, so the same PC is recognised on the watchdog address too (his choice, 2026-11-10). It is a
# signed expiry and nothing else: no name, no generation. It has its own label and its own version, so it can never be taken for a login session, and a session never for a pass.
_PASS_VERSION = "p1"
MIN_PASS_SECONDS = 60
MAX_PASS_SECONDS = 604800


def _pass_signature(secret: str, expiry: int) -> str:
    key = hmac.new(secret.encode("utf-8"), b"clarix-office-pass-v1", hashlib.sha256).digest()
    return hmac.new(key, f"{_PASS_VERSION}.{expiry}".encode("ascii"), hashlib.sha256).hexdigest()


def issue_pass(secret: str, now: datetime, ttl_seconds: int = 43200) -> str:
    """A signed token `p1.<expiry>.<signature>`. It carries no secret and no name, only when it ends; nothing is stored on the server."""
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("a pass needs a control key to be signed with")
    if not _aware(now):
        raise ValueError("now must be a timezone-aware datetime")
    if not MIN_PASS_SECONDS <= int(ttl_seconds) <= MAX_PASS_SECONDS:
        raise ValueError(f"a pass lasts between {MIN_PASS_SECONDS} and {MAX_PASS_SECONDS} seconds")
    expiry = int(now.timestamp()) + int(ttl_seconds)
    return f"{_PASS_VERSION}.{expiry}.{_pass_signature(secret, expiry)}"


def verify_pass(secret, token, now) -> bool:
    """True only for an unexpired pass signed with THIS control key. Anything else, including rubbish of any type, is False and never raises."""
    if not isinstance(secret, str) or not secret.strip() or not isinstance(token, str) or not _aware(now):
        return False
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _PASS_VERSION or not _EXPIRY.fullmatch(parts[1]) or not _MAC.fullmatch(parts[2]):
        return False
    expiry = int(parts[1])
    if not hmac.compare_digest(parts[2].encode("ascii"), _pass_signature(secret, expiry).encode("ascii")):
        return False
    return int(now.timestamp()) < expiry


# ---- The gate -----------------------------------------------------------------------------------------------------------------------------------
# What stays open while access is OFF, exactly: the studios' posts (their own key still applies), the other node's health probe, the admin reset (its own key),
# the control door itself (its own key), and harmless branding/icon files the unavailable page and an installed phone app use.
_OPEN_EXACT = frozenset({
    "/heartbeat", "/event", "/health", "/alerts/reset", "/robots.txt", "/manifest.json", "/sw.js", "/offline.html",
    "/favicon.ico", "/icon-192.png", "/icon-512.png", "/icon-512-maskable.png", "/apple-touch-icon.png",
})
_PAGE_PATHS = frozenset({"/", "/topology"})


def gate_request(method: str, path: str, access_on: bool, is_super: bool) -> str:
    """ALLOW, PAGE or DATA for one request. `path` is the path only; a query string is cut off first so it cannot change the answer."""
    if access_on or is_super:
        return ALLOW
    clean = str(path).split("?", 1)[0].split("#", 1)[0]
    if clean in _OPEN_EXACT or clean == "/control" or clean.startswith("/control/"):
        return ALLOW
    if str(method).upper() == "GET" and clean in _PAGE_PATHS:
        return PAGE
    return DATA


def unavailable_data() -> dict:
    return {"error": "service temporarily unavailable", "detail": "This service is temporarily unavailable. Contact ClarixTech."}


# ---- The pages ----------------------------------------------------------------------------------------------------------------------------------
# A way back to the dashboard from both sign-in pages (his request, 2026-11-17: after a log out the page offered only the staff address). One big, plain link under the card: it is "/" on this
# node's own addresses, where the dashboard is served; the staff address serves no dashboard, so there it is the public dashboard's own address, handed in by the server (the same rule as
# the staff hint: only a plain https address is ever used, so nothing an attacker could shape lands in the page). The colours are written out so the one block serves both pages.
_BACK_STYLE = """
  .back { margin:18px 0 0; }
  .back a { display:flex; align-items:center; justify-content:center; box-sizing:border-box; min-height:48px; padding:10px 18px; border:1px solid #3a4b6b; border-radius:12px; color:#eaf0fa; font-weight:600; text-decoration:none; }
  .back a:hover { border-color:#5aa9ff; color:#5aa9ff; }
  .back a:focus-visible { outline:3px solid #ffffff; outline-offset:3px; }
"""


def _plain_https(url) -> bool:
    return isinstance(url, str) and len(url) <= 200 and _STAFF_WAY_ADDRESS.fullmatch(url) is not None


def _back_link(dashboard_url=None) -> str:
    href = dashboard_url if _plain_https(dashboard_url) else "/"
    return f'<p class="back"><a href="{href}">Back to the dashboard</a></p>'


def login_page(dashboard_url=None) -> str:
    """Where the super user types the control key. The script trades it for a session cookie (POST /control/session) and then opens the dashboard. No <form>
    (the page's security policy forbids form posts), no outside resource, and the key is never put in the address bar. `dashboard_url`: see _back_link."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>ClarixTech Watchdog - control</title>
<style>
  body { margin:0; min-height:100vh; display:grid; place-items:center; padding:16px; background:#070b12; color:#eaf0fa; font:16px/1.5 system-ui, sans-serif; }
  main { width:100%; max-width:26rem; background:#0f1624; border:1px solid #22304a; border-radius:16px; padding:28px 24px; }
  label { display:block; margin:0 0 8px; color:#aab7cc; }
  input { box-sizing:border-box; width:100%; min-height:44px; padding:10px 12px; border-radius:10px; border:1px solid #3a4b6b; background:#070b12; color:#eaf0fa; font:inherit; }
  button { margin-top:14px; min-height:44px; padding:10px 22px; border:0; border-radius:10px; background:#5aa9ff; color:#04101f; font:700 1rem system-ui, sans-serif; cursor:pointer; }
  input:focus-visible, button:focus-visible { outline:3px solid #ffffff; outline-offset:3px; }
  #message { min-height:1.5em; margin:12px 0 0; color:#ffb4b4; }
__BACK_STYLE__</style>
</head>
<body>
<main>
  <h1>Control access</h1>
  <label for="key">Control key</label>
  <input id="key" type="password" autocomplete="off" spellcheck="false">
  <button id="go" type="button">Open</button>
  <p id="message" role="status" aria-live="polite"></p>
  __BACK__
</main>
<script>
  var box = document.getElementById("key"), message = document.getElementById("message");
  function go() {
    message.textContent = "";
    fetch("/control/session", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({key: box.value}), credentials: "same-origin"})
      .then(function (reply) { if (reply.ok) { box.value = ""; location.href = "/control/panel"; } else { message.textContent = reply.status === 429 ? "Too many tries. Wait a minute." : "That key was not accepted."; } })
      .catch(function () { message.textContent = "The server could not be reached."; });
  }
  document.getElementById("go").addEventListener("click", go);
  box.addEventListener("keydown", function (event) { if (event.key === "Enter") { go(); } });
</script>
</body>
</html>
""".replace("__BACK_STYLE__", _BACK_STYLE + glass.LOGIN_STYLE).replace("__BACK__", _back_link(dashboard_url))


# ---- The page -----------------------------------------------------------------------------------------------------------------------------------
def unavailable_page() -> str:
    """The branded page users see while access is not offered, in the design of the "not authorised" card (his words, 2026-11-23: that one, with the dog logo, and everything CENTRED): the dog
    above, WATCHDOG and CLARIXTECH GROUP on the centre line under it, a gradient bar along the top of the card, one orange status chip, one headline, the agreed sentence, two ways to reach
    ClarixTech and a way in for staff. One self-contained file (no outside font, image or link except the contact button), one small script that only asks this site's own /health whether the
    service is back and then reloads, readable on a phone, motion switched off for people who ask their device to reduce it. Wording agreed in the unpublished design notes (and never "switched off":
    his words of 2026-11-16)."""
    dog = brand.dog_svg("logo", "page")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="color-scheme" content="dark">
<title>ClarixTech Watchdog</title>
<style>
  :root {{ --bg:#05070c; --surface:#0a0f18; --surface-2:#0f1621; --line:#26354a; --text:#eef3fa; --muted:#8190a6; --accent:#6cc8f2; --accent-ink:#04101f;
          --green:#3ddc97; --green-rgb:61,220,151; --yellow:#f5c542; --yellow-rgb:245,197,66; --orange:#ff9a2e; --orange-rgb:255,154,46; color-scheme:dark; }}
  * {{ box-sizing:border-box; }}
  html, body {{ height:100%; margin:0; }}
  body {{ background:var(--bg); color:var(--text); font:16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; display:grid; place-items:center; padding:20px; overflow-x:hidden; }}
  .glow {{ position:fixed; inset:0; z-index:0; background:radial-gradient(900px 420px at 50% -80px, rgba(var(--orange-rgb),.16), transparent 70%), radial-gradient(700px 380px at 90% 110%, rgba(var(--green-rgb),.1), transparent 70%); }}
  main {{ position:relative; z-index:1; width:100%; max-width:35rem; padding:34px 30px 24px; overflow:hidden; text-align:center; border:1px solid var(--line); border-radius:22px;
    background:linear-gradient(180deg, rgba(19,28,43,.94), rgba(10,15,24,.94)); box-shadow:0 30px 80px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.05); }}
  main::before {{ content:""; position:absolute; left:0; right:0; top:0; height:4px; background:linear-gradient(90deg, var(--green), var(--yellow), var(--orange)); }}
  .brandrow {{ display:flex; flex-direction:column; align-items:center; gap:14px; margin:0 0 24px; }}
  .logo {{ width:84px; height:84px; flex:none; margin:0 auto; }}
  .wordmark {{ font-size:1.35rem; font-weight:800; letter-spacing:.2em; text-indent:.2em; line-height:1.1; }}
  .group {{ margin-top:5px; color:var(--muted); font-size:.72rem; font-weight:700; letter-spacing:.24em; text-indent:.24em; }}
  .state {{ display:inline-flex; align-items:center; gap:8px; margin:0 0 14px; padding:5px 13px; border:1px solid rgba(var(--orange-rgb),.45); border-radius:999px; background:rgba(var(--orange-rgb),.1);
    color:var(--orange); font-size:.78rem; font-weight:700; letter-spacing:.06em; }}
  .state i {{ width:8px; height:8px; border-radius:50%; background:var(--orange); box-shadow:0 0 10px rgba(var(--orange-rgb),.8); }}
  h1 {{ margin:0 0 12px; font-size:clamp(1.5rem, 4.6vw, 1.9rem); line-height:1.2; letter-spacing:-.01em; }}
  p {{ margin:0 auto 22px; max-width:28rem; color:var(--muted); font-size:1.02rem; }}
  .actions {{ display:flex; flex-wrap:wrap; justify-content:center; align-items:center; gap:12px; }}
  .button {{ display:inline-flex; align-items:center; justify-content:center; min-height:46px; padding:12px 26px; border-radius:12px; background:var(--accent); color:var(--accent-ink); font-weight:700; text-decoration:none; }}
  .mail {{ display:inline-flex; align-items:center; justify-content:center; min-height:46px; padding:12px 20px; border-radius:12px; border:1px solid var(--line); color:var(--text); text-decoration:none; }}
  .button:hover {{ filter:brightness(1.08); }}
  .mail:hover {{ border-color:var(--accent); }}
  .foot {{ display:flex; flex-direction:column; align-items:center; gap:8px; margin-top:26px; padding-top:16px; border-top:1px solid var(--line); font-size:.82rem; color:var(--muted); }}
  .staff {{ color:var(--text); text-decoration:none; border-bottom:1px solid #3a4b6b; padding:6px 0; }}
  .button:focus-visible, .mail:focus-visible, .staff:focus-visible {{ outline:3px solid #ffffff; outline-offset:3px; }}
  @media (max-width:480px) {{ main {{ padding:26px 18px 20px; }} .logo {{ width:68px; height:68px; }} .wordmark {{ font-size:1.15rem; }} .button, .mail {{ width:100%; }} }}
  @media (prefers-reduced-motion: reduce) {{ * {{ animation:none !important; transition:none !important; }} }}
{brand.DOG_STYLE}{glass.UNAVAILABLE_STYLE}</style>
</head>
<body>
<div class="glow" aria-hidden="true"></div>
<main>
  <div class="brandrow">
    {dog}
    <div><div class="wordmark">WATCHDOG</div><div class="group">CLARIXTECH GROUP</div></div>
  </div>
  <span class="state"><i></i>Unavailable</span>
  <h1>Service temporarily unavailable</h1>
  <p>{OFF_TEXT}</p>
  <div class="actions">
    <a class="button" href="{CONTACT_URL}">Contact ClarixTech</a>
    <a class="mail" href="mailto:{SUPPORT_EMAIL}">{SUPPORT_EMAIL}</a>
  </div>
  <div class="foot"><span>This page opens the dashboard by itself when the service is back.</span><a class="staff" href="/control/login">Staff sign in</a></div>
</main>
<script>
  // When the service is back this page opens the dashboard by itself: it asks this site's open /health every 5 s. A failed check changes nothing, and it never reloads more than once in
  // 20 s (so an odd answer can never make it loop).
  (function () {{
    function resume() {{
      try {{
        var last = Number(sessionStorage.getItem("wd-resume") || 0);
        if (Date.now() - last < 20000) {{ return; }}
        sessionStorage.setItem("wd-resume", String(Date.now()));
      }} catch (e) {{}}
      location.reload();
    }}
    function look() {{
      fetch("/health", {{ cache: "no-store", credentials: "omit" }})
        .then(function (reply) {{ return reply.json(); }})
        .then(function (data) {{ if (data && data.access === "on") {{ resume(); }} }})
        .catch(function () {{}});
    }}
    setInterval(look, 5000);
  }})();
</script>
</body>
</html>
"""


def off_overlay_html() -> str:
    """The same message as a layer for a dashboard that is already open, in the same design (dog and wordmark centred, the gradient bar, the chip). It starts hidden; the page shows it the
    moment access stops being offered and hides it again when it is back, so nothing is refreshed and the page keeps the browser's permission to play the siren. No script (the dashboard's
    own code shows and hides it) and no outside resource."""
    dog = brand.dog_svg("off-logo", "off")
    return f"""<style>
#off-screen[hidden] {{ display:none; }}
#off-screen, #off-screen * {{ box-sizing:border-box; }}
#off-screen {{ position:fixed; inset:0; z-index:100000; display:grid; place-items:center; padding:20px; overflow:auto; color:#eef3fa; font:16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background:radial-gradient(900px 420px at 50% -80px, rgba(255,154,46,.16), transparent 70%), radial-gradient(700px 380px at 90% 110%, rgba(61,220,151,.1), transparent 70%), #05070c; }}
#off-screen .card {{ position:relative; width:100%; max-width:35rem; padding:34px 30px 24px; overflow:hidden; text-align:center; border:1px solid #26354a; border-radius:22px;
  background:linear-gradient(180deg, rgba(19,28,43,.96), rgba(10,15,24,.96)); box-shadow:0 30px 80px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.05); }}
#off-screen .card::before {{ content:""; position:absolute; left:0; right:0; top:0; height:4px; background:linear-gradient(90deg, #3ddc97, #f5c542, #ff9a2e); }}
#off-screen .brandrow {{ display:flex; flex-direction:column; align-items:center; gap:14px; margin:0 0 24px; }}
#off-screen .off-logo {{ width:84px; height:84px; flex:none; margin:0 auto; }}
#off-screen .wordmark {{ font-size:1.35rem; font-weight:800; letter-spacing:.2em; text-indent:.2em; line-height:1.1; }}
#off-screen .group {{ margin-top:5px; color:#8190a6; font-size:.72rem; font-weight:700; letter-spacing:.24em; text-indent:.24em; }}
#off-screen .state {{ display:inline-flex; align-items:center; gap:8px; margin:0 0 14px; padding:5px 13px; border:1px solid rgba(255,154,46,.45); border-radius:999px; background:rgba(255,154,46,.1);
  color:#ff9a2e; font-size:.78rem; font-weight:700; letter-spacing:.06em; }}
#off-screen .state i {{ width:8px; height:8px; border-radius:50%; background:#ff9a2e; box-shadow:0 0 10px rgba(255,154,46,.8); }}
#off-screen h1 {{ margin:0 0 12px; font-size:clamp(1.5rem, 4.6vw, 1.9rem); line-height:1.2; letter-spacing:-.01em; }}
#off-screen p {{ margin:0 auto 22px; max-width:28rem; color:#8190a6; font-size:1.02rem; }}
#off-screen .actions {{ display:flex; flex-wrap:wrap; justify-content:center; align-items:center; gap:12px; }}
#off-screen a.go {{ display:inline-flex; align-items:center; justify-content:center; min-height:46px; padding:12px 26px; border-radius:12px; background:#6cc8f2; color:#04101f; font-weight:700; text-decoration:none; }}
#off-screen a.mail {{ display:inline-flex; align-items:center; justify-content:center; min-height:46px; padding:12px 20px; border-radius:12px; border:1px solid #26354a; color:#eef3fa; text-decoration:none; }}
#off-screen .foot {{ display:flex; flex-direction:column; align-items:center; margin-top:26px; padding-top:16px; border-top:1px solid #26354a; font-size:.82rem; }}
#off-screen a.staff {{ color:#eef3fa; text-decoration:none; border-bottom:1px solid #3a4b6b; padding:6px 0; }}
#off-screen a:focus-visible {{ outline:3px solid #ffffff; outline-offset:3px; }}
@media (max-width:480px) {{ #off-screen .card {{ padding:26px 18px 20px; }} #off-screen .off-logo {{ width:68px; height:68px; }} #off-screen .wordmark {{ font-size:1.15rem; }} #off-screen a.go, #off-screen a.mail {{ width:100%; }} }}
@media (prefers-reduced-motion: reduce) {{ #off-screen * {{ animation:none !important; }} }}
{brand.DOG_STYLE}{glass.OVERLAY_STYLE}</style>
<div id="off-screen" role="status" hidden>
  <div class="card">
    <div class="brandrow">
      {dog}
      <div><div class="wordmark">WATCHDOG</div><div class="group">CLARIXTECH GROUP</div></div>
    </div>
    <span class="state"><i></i>Unavailable</span>
    <h1>Service temporarily unavailable</h1>
    <p>{OFF_TEXT}</p>
    <div class="actions">
      <a class="go" href="{CONTACT_URL}">Contact ClarixTech</a>
      <a class="mail" href="mailto:{SUPPORT_EMAIL}">{SUPPORT_EMAIL}</a>
    </div>
    <div class="foot"><a class="staff" href="/control/login">Staff sign in</a></div>
  </div>
</div>
"""


_PAGE_STYLE = """
  :root { --bg:#070b12; --card:#0f1624; --line:#22304a; --text:#eaf0fa; --muted:#aab7cc; --accent:#5aa9ff; --accent-ink:#04101f; --bad:#ff7a7a; --good:#5be3a1; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding:16px; }
  main { width:100%; max-width:56rem; margin:0 auto; }
  h1 { font-size:1.4rem; margin:0 0 4px; }
  h2 { font-size:1.05rem; margin:0 0 8px; color:var(--muted); font-weight:600; }
  p { margin:0 0 12px; color:var(--muted); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px 18px; margin:0 0 14px; }
  label { display:block; margin:0 0 6px; color:var(--muted); }
  input { width:100%; min-height:48px; padding:10px 12px; margin:0 0 14px; border-radius:10px; border:1px solid #3a4b6b; background:var(--bg); color:var(--text); font:inherit; }
  button { min-height:48px; padding:10px 22px; border:0; border-radius:12px; background:var(--accent); color:var(--accent-ink); font:700 1rem system-ui, sans-serif; cursor:pointer; }
  button:disabled { opacity:.5; cursor:wait; }
  button.off { background:#ff8a8a; }
  button.on { background:var(--good); }
  button.quiet { background:transparent; color:var(--text); border:1px solid #3a4b6b; }
  input:focus-visible, button:focus-visible, a:focus-visible { outline:3px solid #ffffff; outline-offset:3px; }
  a { color:var(--accent); }
  #message { min-height:1.5em; margin:12px 0 0; color:var(--bad); }
  .row { display:flex; flex-wrap:wrap; gap:12px; }
  dl { margin:0; display:grid; grid-template-columns:auto 1fr; gap:4px 14px; }
  dt { color:var(--muted); }
  dd { margin:0; font-weight:600; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); }
  .banner { padding:10px 14px; border-radius:10px; margin:0 0 14px; background:#3b1a1a; color:#ffd6d6; font-weight:600; }
  h3 { font-size:.95rem; margin:16px 0 6px; color:var(--text); font-weight:600; }
  select { width:100%; min-height:48px; padding:10px 12px; margin:0 0 14px; border-radius:10px; border:1px solid #3a4b6b; background:var(--bg); color:var(--text); font:inherit; }
  summary { cursor:pointer; font-weight:600; margin:0 0 10px; }
  details.section { border-top:1px solid var(--line); margin:12px 0 0; padding-top:10px; }
  details.section > summary { color:var(--text); }
  input[type=checkbox] { width:24px; height:24px; min-height:24px; margin:0 6px 0 0; padding:0; vertical-align:middle; }
  .check { display:inline-flex; align-items:center; margin:0 16px 8px 0; color:var(--text); }
  .chips { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 6px; }
  .chip { display:inline-flex; gap:8px; align-items:center; border:1px solid #3a4b6b; border-radius:999px; padding:6px 12px; color:var(--text); }
  .chip small { color:var(--muted); }
  .tag { color:#ffd27a; font-weight:600; }
  .item { border:1px solid var(--line); border-radius:10px; padding:10px 12px; margin:0 0 10px; }
  .item p { margin:0 0 6px; }
  .strong { color:var(--text); font-weight:600; }
  .grid2 { display:grid; grid-template-columns:repeat(auto-fit, minmax(13rem, 1fr)); gap:0 14px; align-items:start; }
  .hint { margin:6px 0 12px; color:var(--muted); font-size:.85rem; line-height:1.35; }
  button.small { min-height:44px; padding:6px 14px; font-size:.9rem; margin:0 8px 8px 0; }
  .chip button.small { margin:0; }          /* inside a chip the button's own 8px margin made the chip lopsided (Finish shift sat off centre, 2026-11-23) */
  @media (prefers-reduced-motion: reduce) { * { animation:none !important; transition:none !important; } }
"""

_PANEL_STYLE = """
  /* ---- The control page's own design (his words, 2026-11-16: "too basic, make it presentable"). It sits on top of the shared base styles above, so every class the scripts build keeps working. ---- */
  :root { --bg:#05070c; --card:#0a0f18; --card-2:#0f1621; --line:#26354a; --line-soft:#182233; --text:#eef3fa; --text-2:#c3cedd; --muted:#8e9db3; --accent:#6cc8f2; --accent-ink:#04101f;
          --bad:#ff7a85; --good:#3ddc97; --amber:#f5a524; --red:#ff4d5e; }
  html { background:var(--bg); }
  body { padding:0; background:radial-gradient(60% 40% at 12% 0%, rgba(108,200,242,.10), transparent 70%), radial-gradient(45% 35% at 95% 8%, rgba(255,154,46,.07), transparent 70%), var(--bg); background-attachment:fixed;
         font:15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; letter-spacing:.005em; }
  .shell { max-width:74rem; margin:0 auto; padding:0 20px 64px; }
  main { max-width:none; }
  /* top bar */
  .topbar { position:sticky; top:0; z-index:20; margin:0 -20px 24px; padding:14px 20px; display:flex; align-items:center; gap:14px; flex-wrap:wrap; border-bottom:1px solid var(--line);
            background:rgba(5,7,12,.82); -webkit-backdrop-filter:blur(12px); backdrop-filter:blur(12px); }
  .mark { width:42px; height:42px; flex:none; display:grid; place-items:center; border-radius:12px; border:1px solid #2b4666; background:linear-gradient(145deg, #17324f, #0b1727); }
  .mark svg { width:25px; height:25px; }
  .brand { line-height:1.2; }
  .brand .eyebrow { display:block; font-size:.7rem; letter-spacing:.22em; text-transform:uppercase; color:var(--muted); }
  .brand h1 { margin:2px 0 0; font-size:1.3rem; letter-spacing:-.01em; color:var(--text); }
  .top-actions { margin-left:auto; display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  .who { display:inline-flex; align-items:center; gap:8px; padding:7px 14px; border-radius:999px; border:1px solid var(--line); background:rgba(255,255,255,.03); color:var(--text-2); font-size:.82rem; }
  .who i { width:8px; height:8px; border-radius:50%; background:var(--good); box-shadow:0 0 0 3px rgba(61,220,151,.18); }
  a.btn, button.btn { display:inline-flex; align-items:center; justify-content:center; min-height:44px; padding:0 18px; border-radius:12px; border:1px solid var(--line); background:rgba(255,255,255,.03); color:var(--text);
                       font:600 .88rem system-ui, sans-serif; text-decoration:none; cursor:pointer; }
  a.btn:hover, button.btn:hover { border-color:var(--accent); color:var(--accent); }
  /* cards */
  .card { position:relative; margin:0 0 18px; padding:22px 24px; border:1px solid var(--line); border-radius:18px; background:linear-gradient(180deg, rgba(17,25,39,.92), rgba(10,15,24,.94));
          box-shadow:0 14px 40px rgba(0,0,0,.32), inset 0 1px 0 rgba(255,255,255,.04); }
  .card > p, .card-body > p { color:var(--muted); }
  .card-head { display:flex; align-items:center; gap:14px; margin:0 0 16px; }
  .ico { width:40px; height:40px; flex:none; display:grid; place-items:center; border-radius:11px; border:1px solid #2b4666; background:linear-gradient(145deg, rgba(108,200,242,.16), rgba(108,200,242,.04)); color:var(--accent); }
  .ico svg { width:21px; height:21px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }
  .card-head h2 { margin:0; font-size:1.1rem; color:var(--text); font-weight:700; letter-spacing:-.005em; }
  .card-head .sub { display:block; margin-top:1px; color:var(--muted); font-size:.84rem; font-weight:400; }
  .card-head .tail { margin-left:auto; }
  /* folding cards: the whole card is a details element whose summary is the header */
  details.fold-card { padding:0; }
  details.fold-card > summary { list-style:none; cursor:pointer; padding:18px 24px; margin:0; display:flex; align-items:center; gap:14px; border-radius:18px; min-height:44px; }
  details.fold-card > summary::-webkit-details-marker { display:none; }
  details.fold-card > summary::after { content:""; margin-left:auto; flex:none; width:9px; height:9px; border-right:2px solid var(--muted); border-bottom:2px solid var(--muted); transform:rotate(45deg); transition:transform .15s; }
  details.fold-card[open] > summary::after { transform:rotate(-135deg); }
  details.fold-card[open] > summary { border-bottom:1px solid var(--line-soft); border-radius:18px 18px 0 0; }
  details.fold-card > summary h2 { margin:0; font-size:1.1rem; color:var(--text); font-weight:700; }
  details.fold-card > summary .sub { display:block; color:var(--muted); font-size:.84rem; font-weight:400; }
  details.fold-card > summary:focus-visible { outline:3px solid var(--accent); outline-offset:-3px; }
  .card-body { padding:20px 24px 24px; }
  .pill { margin-left:auto; padding:4px 11px; border-radius:999px; font-size:.7rem; font-weight:700; letter-spacing:.08em; border:1px solid var(--line); }
  .pill-good { color:var(--good); border-color:rgba(61,220,151,.45); background:rgba(61,220,151,.08); }
  .pill-bad { color:var(--bad); border-color:rgba(255,122,133,.5); background:rgba(255,77,94,.08); }
  .pill-amber { color:#ffd08a; border-color:rgba(245,165,36,.45); background:rgba(245,165,36,.09); }
  /* Which nodes are up (his request, 2026-11-23: the Nodes card repeated the Controls and told him nothing): one line of two pills in the Controls card. The words say it; colour only backs them up. */
  .node-strip { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 14px; }
  .node-pill { display:inline-flex; align-items:center; gap:8px; padding:5px 13px; border:1px solid var(--line); border-radius:999px; font-size:.86rem; color:var(--text); background:rgba(255,255,255,.03); }
  .node-pill.up { border-color:rgba(61,220,151,.4); }
  .node-pill.down { border-color:rgba(255,122,133,.55); background:rgba(255,77,94,.08); color:var(--bad); }
  .node-dot { flex:none; width:9px; height:9px; border-radius:50%; background:var(--muted); }
  .node-pill.up .node-dot { background:var(--good); box-shadow:0 0 0 3px rgba(61,220,151,.16); }
  .node-pill.down .node-dot { background:var(--red); box-shadow:0 0 0 3px rgba(255,77,94,.16); }
  .banner { margin:0 0 18px; padding:13px 18px; border-radius:14px; border:1px solid rgba(245,165,36,.45); background:rgba(245,165,36,.09); color:#ffd9a0; font-weight:600; }
  /* the control pairs and the matrix look */
  .ctl-pair { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
  button.mx-btn.ctl-btn { min-height:92px; font-size:1.3rem; letter-spacing:.05em; border-radius:14px; }
  .ctl-note { color:var(--muted); font-size:.85rem; margin:10px 0 0; min-height:1.2em; }
  #message { min-height:1.4em; margin:10px 0 0; }
  .mx-groups { gap:16px; }
  .mx-group { border:1px solid var(--line-soft); border-radius:14px; padding:14px; background:rgba(255,255,255,.02); }
  .mx-label { letter-spacing:.12em; font-size:.72rem; }
  /* shared table look */
  /* position:relative is what keeps the page from scrolling sideways on a phone (his report of 2026-11-17, measured at 375 px: the page was 512 px wide). The hidden .sr label inside a table is
     positioned absolutely; a scroll box that is not itself positioned does not clip it, so the label escaped the box and widened the whole page. */
  .tbl-wrap, .mx-wrap { position:relative; overflow-x:auto; border:1px solid var(--line); border-radius:12px; margin:0 0 14px; }
  table.tbl { width:100%; min-width:30rem; border-collapse:collapse; }
  table.tbl thead th { background:#111b2c; color:var(--muted); font-size:.7rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; padding:10px 14px; border-bottom:1px solid var(--line); text-align:left; }
  table.tbl tbody th, table.tbl tbody td { padding:11px 14px; border-bottom:1px solid var(--line-soft); vertical-align:top; line-height:1.4; text-align:left; }
  table.tbl tbody tr:last-child > th, table.tbl tbody tr:last-child > td { border-bottom:0; }
  table.tbl tbody tr:nth-child(odd) { background:rgba(255,255,255,.018); }
  table.tbl tbody th { color:var(--text); font-weight:700; white-space:nowrap; }
  table.tbl .num { text-align:right; font-variant-numeric:tabular-nums; }
  table.tbl .dim { color:var(--muted); }
  /* accordions inside a card */
  details.section { border-top:1px solid var(--line-soft); margin:14px 0 0; padding-top:4px; }
  details.section > summary, details.sub-fold > summary { cursor:pointer; min-height:44px; display:flex; align-items:center; gap:10px; margin:0; color:var(--text); font-weight:600; }
  details.sub-fold { border-top:1px solid var(--line-soft); margin:12px 0 0; }
  details.sub-fold > summary .sum { color:var(--muted); font-weight:400; font-size:.85rem; }
  .item { border:1px solid var(--line); border-radius:12px; padding:12px 14px; margin:0 0 10px; background:rgba(255,255,255,.02); }
  .chip { background:rgba(255,255,255,.04); border-color:var(--line); }
  /* buttons and inputs */
  button { border-radius:12px; font-family:system-ui, sans-serif; }
  button.quiet { border:1px solid var(--line); background:rgba(255,255,255,.03); }
  button.small { min-height:44px; padding:6px 16px; }
  input, select { border-radius:12px; border:1px solid var(--line); background:#070b12; }
  input:focus, select:focus { border-color:var(--accent); outline:none; box-shadow:0 0 0 3px rgba(108,200,242,.2); }
  /* incident reports */
  .rep-tools { display:flex; flex-wrap:wrap; gap:12px; align-items:center; margin:0 0 10px; }
  .rep-tools select { width:auto; margin:0; min-height:44px; }
  .rep-word { display:inline-block; font-size:.68rem; font-weight:700; letter-spacing:.09em; padding:3px 9px; border-radius:999px; border:1px solid var(--line); }
  .rep-word.rep-open { color:#ffd08a; border-color:rgba(245,165,36,.5); background:rgba(245,165,36,.09); }
  .rep-word.rep-done { color:var(--good); border-color:rgba(61,220,151,.45); background:rgba(61,220,151,.07); }
  .rep-facts { grid-template-columns:minmax(8rem, 13rem) 1fr; padding:4px 0 6px; }
  .rep-facts dd { font-weight:400; overflow-wrap:anywhere; }
  .chart { margin:4px 0 14px; display:grid; gap:10px; }
  .bar-row { display:grid; grid-template-columns:minmax(6rem, 10rem) 1fr minmax(5rem, auto); align-items:center; gap:12px; }
  .bar-name { color:var(--text); font-weight:600; overflow-wrap:anywhere; }
  .bar-track { height:14px; border-radius:999px; background:#111b2c; border:1px solid var(--line-soft); overflow:hidden; }
  .bar-fill { height:100%; border-radius:999px; background:linear-gradient(90deg, #3b8fd0, var(--accent)); }
  .bar-val { text-align:right; color:var(--text); font-weight:700; font-variant-numeric:tabular-nums; }
  .bar-val small { display:block; color:var(--muted); font-weight:400; font-size:.74rem; }
  .chart-note { color:var(--muted); font-size:.8rem; }
  @media (max-width:640px) { .shell { padding:0 14px 48px; } .topbar { margin:0 -14px 18px; padding:12px 14px; } .card { padding:18px 16px; } .card-body { padding:16px; } .bar-row { grid-template-columns:1fr; gap:4px; }
                              .rep-facts { grid-template-columns:1fr; } .rep-facts dt { margin-top:6px; } details.fold-card > summary { padding:16px; } }
  @media (prefers-reduced-motion: reduce) { * { animation:none !important; transition:none !important; } }
  .sr { position:absolute; width:1px; height:1px; margin:-1px; padding:0; border:0; overflow:hidden; clip:rect(0 0 0 0); white-space:nowrap; }
  /* every folding section shows a chevron (a flex summary loses the browser's own marker) */
  details.section > summary, details.sub-fold > summary, details.mx-fold > summary { list-style:none; }
  details.section > summary::-webkit-details-marker, details.sub-fold > summary::-webkit-details-marker, details.mx-fold > summary::-webkit-details-marker { display:none; }
  details.section > summary::before, details.sub-fold > summary::before, details.mx-fold > summary::before { content:""; flex:none; width:7px; height:7px; margin-right:4px; border-right:2px solid var(--muted); border-bottom:2px solid var(--muted); transform:rotate(-45deg); transition:transform .15s; }
  details.section[open] > summary::before, details.sub-fold[open] > summary::before, details.mx-fold[open] > summary::before { transform:rotate(45deg); }
  table.tbl td.nowrap { white-space:nowrap; }
  /* Maintenance card: one row per playout, the state in words AND a see-through water red (colour is never the only signal). The card itself takes the same red while anything is in maintenance. */
<!--SUPER-->
  /* Latency: glass key figures, a mini chart of the round trip, and a glass card per studio with two bars that glide when the numbers change */
  .lat-kpis { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 12rem), 1fr)); gap:12px; margin:0 0 14px; }
  .lat-kpi { position:relative; overflow:hidden; padding:12px 14px 14px; border:1px solid rgba(255,255,255,.1); border-radius:20px;
             background:linear-gradient(155deg, rgba(255,255,255,.1), rgba(255,255,255,.025) 60%), rgba(12,18,30,.4); box-shadow:inset 0 1px 0 rgba(255,255,255,.16), 0 10px 26px rgba(0,0,0,.22); }
  .lat-kpi small { display:block; color:var(--muted); font-size:.68rem; letter-spacing:.09em; text-transform:uppercase; font-weight:700; }
  .lat-kpi b { display:block; margin-top:2px; font-size:1.7rem; letter-spacing:-.02em; color:var(--text); font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
  .lat-kpi b i { margin-left:2px; font-style:normal; font-size:.9rem; font-weight:600; color:var(--muted); }
  .lat-word { display:block; font-size:.84rem; color:var(--muted); }
  .lat-kpi.tone-good { border-color:rgba(61,220,151,.45); background:linear-gradient(155deg, rgba(61,220,151,.22), rgba(61,220,151,.05) 60%), rgba(12,18,30,.4); box-shadow:inset 0 1px 0 rgba(210,255,230,.32), 0 12px 30px rgba(61,220,151,.12); }
  .lat-kpi.tone-good .lat-word { color:var(--good); }
  .lat-kpi.tone-ok { border-color:rgba(245,165,36,.5); background:linear-gradient(155deg, rgba(245,165,36,.2), rgba(245,165,36,.05) 60%), rgba(12,18,30,.4); }
  .lat-kpi.tone-ok .lat-word { color:#ffd08a; }
  .lat-kpi.tone-bad { border-color:rgba(255,122,133,.55); background:linear-gradient(155deg, rgba(255,77,94,.22), rgba(255,77,94,.05) 60%), rgba(12,18,30,.4); }
  .lat-kpi.tone-bad .lat-word { color:var(--bad); }
  .lat-spark { display:flex; align-items:flex-end; gap:2px; height:30px; margin-top:10px; }
  .lat-spark i { flex:1 1 0; min-width:2px; border-radius:2px 2px 0 0; background:linear-gradient(180deg, rgba(108,200,242,.95), rgba(108,200,242,.25)); }
  .lat-studios { display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 20rem), 1fr)); gap:12px; }
  .lat-studio { padding:12px 14px 12px; border:1px solid rgba(255,255,255,.1); border-radius:20px; background:linear-gradient(155deg, rgba(255,255,255,.09), rgba(255,255,255,.02) 60%), rgba(12,18,30,.4); box-shadow:inset 0 1px 0 rgba(255,255,255,.14), 0 10px 26px rgba(0,0,0,.2); }
  .lat-head { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:6px 10px; margin:0 0 8px; }
  .lat-name { font-size:1rem; color:var(--text); }
  .lat-chip { padding:3px 10px; border:1px solid rgba(255,255,255,.2); border-radius:999px; font-size:.72rem; font-weight:700; letter-spacing:.05em; color:var(--muted); }
  .lat-chip.sync { color:var(--good); border-color:rgba(61,220,151,.5); background:rgba(61,220,151,.1); }
  .lat-chip.skew { color:#ffd08a; border-color:rgba(245,165,36,.5); background:rgba(245,165,36,.1); }
  .lat-chip.off { color:var(--bad); border-color:rgba(255,122,133,.55); background:rgba(255,77,94,.1); }
  .lat-bar-row { display:grid; grid-template-columns:5rem minmax(0, 1fr) 3.9rem; align-items:center; gap:10px; margin:6px 0; }
  .lat-bar-row small { color:var(--muted); font-size:.74rem; }
  .lat-track { height:10px; overflow:hidden; border-radius:999px; background:rgba(255,255,255,.07); border:1px solid rgba(255,255,255,.1); }
  .lat-fill { display:block; width:0; height:100%; border-radius:999px; background:linear-gradient(90deg, #3b8fd0, var(--accent)); }
  .lat-fill.other { background:linear-gradient(90deg, #6a5bd6, #a89bff); }
  .lat-val { text-align:right; font-size:.86rem; color:var(--text); font-variant-numeric:tabular-nums; }
  .lat-note { margin:14px 0 0; }
  @media (prefers-reduced-motion:no-preference) { .lat-fill { transition:width .8s var(--g-ease); } .lat-spark i { transition:height .5s var(--g-ease); } }
  .pill-maint { color:#ffd6db; border-color:rgba(255,96,112,.55); background:rgba(255,96,112,.12); }
  details.fold-card.maint-live { border-color:rgba(255,96,112,.55); background:linear-gradient(158deg, rgba(255,96,112,.32), rgba(255,96,112,.1) 50%, rgba(255,96,112,.04)), rgba(12,18,30,.42); box-shadow:0 14px 40px rgba(255,96,112,.22), inset 0 1px 0 rgba(255,228,232,.38); }
  details.fold-card.maint-live[open] > summary { border-bottom-color:rgba(255,96,112,.3); }
  .maint-list { list-style:none; margin:0; padding:0; display:grid; gap:10px; }
  .maint-row { display:flex; flex-wrap:wrap; align-items:center; gap:8px 14px; padding:12px 14px; border:1px solid var(--line); border-radius:12px; background:rgba(255,255,255,.025); }
  .maint-row.is-on { border-color:rgba(255,96,112,.6); background:linear-gradient(158deg, rgba(255,96,112,.36), rgba(255,96,112,.12) 55%, rgba(255,96,112,.05)), rgba(12,18,30,.4); box-shadow:0 14px 34px rgba(255,96,112,.2), inset 0 1px 0 rgba(255,228,232,.38); }
  .maint-name { font-weight:700; min-width:8.5rem; }
  .maint-row .pill { margin-left:0; }
  .maint-row button.small { margin:0 0 0 auto; }
  #maint-msg { min-height:1.2em; margin:0 0 10px; }
  /* Staff: one quiet glass card per person. The state is in words (ADMIN, ON SHIFT, DISABLED); colour only backs it up. */
  .pill-plain { color:var(--text-2); border-color:var(--line); background:rgba(255,255,255,.04); }
  .pill-admin { color:var(--accent); border-color:rgba(108,200,242,.5); background:rgba(108,200,242,.1); }
  .ppl-list { list-style:none; margin:0 0 14px; padding:0; display:grid; gap:12px; grid-template-columns:repeat(auto-fill, minmax(min(100%, 24rem), 1fr)); }   /* two or three across on a wide screen, one on a phone */
  .ppl-card { display:grid; grid-template-columns:auto minmax(0, 1fr) auto; align-items:center; gap:4px 12px; padding:12px 14px; border:1px solid rgba(255,255,255,.1); border-radius:20px;
              background:linear-gradient(155deg, rgba(255,255,255,.1), rgba(255,255,255,.025) 60%), rgba(12,18,30,.4); box-shadow:inset 0 1px 0 rgba(255,255,255,.16), 0 10px 26px rgba(0,0,0,.22); }
  .ppl-card.is-on { border-color:rgba(61,220,151,.5); background:linear-gradient(155deg, rgba(61,220,151,.24), rgba(61,220,151,.06) 60%), rgba(12,18,30,.4); box-shadow:inset 0 1px 0 rgba(210,255,230,.34), 0 12px 30px rgba(61,220,151,.14); }
  .ppl-avatar { width:42px; height:42px; border-radius:50%; display:grid; place-items:center; font-weight:700; font-size:1.05rem; color:#fff; border:1px solid rgba(255,255,255,.3);
                background:linear-gradient(145deg, rgba(108,200,242,.55), rgba(124,140,255,.4)); box-shadow:inset 0 1px 0 rgba(255,255,255,.45); }
  .ppl-card.is-admin .ppl-avatar { background:linear-gradient(145deg, rgba(108,200,242,.85), rgba(61,140,255,.55)); }
  .ppl-card.is-on .ppl-avatar { background:linear-gradient(145deg, rgba(61,220,151,.75), rgba(40,170,130,.5)); }
  .ppl-card.is-off .ppl-avatar { background:rgba(255,255,255,.07); color:var(--muted); }
  .ppl-card.is-off .ppl-name { color:var(--muted); }
  .ppl-main { min-width:0; }
  .ppl-line { display:flex; flex-wrap:wrap; align-items:baseline; gap:0 8px; }
  .ppl-name { font-size:1rem; color:var(--text); overflow-wrap:anywhere; }
  .ppl-user { color:var(--muted); font-size:.82rem; overflow-wrap:anywhere; }
  .ppl-tags { display:flex; flex-wrap:wrap; gap:6px; margin-top:4px; }
  .ppl-tags .pill { margin-left:0; padding:2px 9px; }
  .ppl-side { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:8px; }
  .ppl-actions { grid-column:1 / -1; display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; padding-top:10px; border-top:1px solid rgba(255,255,255,.1); }
  .ppl-actions[hidden] { display:none; }
  .ppl-side button.small, .ppl-actions button.small { margin:0; padding:6px 14px; font-size:.86rem; }
  button.danger { color:var(--bad); border-color:rgba(255,122,133,.4); }
  @media (max-width:640px) { .ppl-card { grid-template-columns:auto minmax(0, 1fr); } .ppl-side { grid-column:1 / -1; justify-content:flex-start; } }
<!--/SUPER-->
  /* The On shift chip: its button never breaks its own words, and on a phone the chip is a small card (name and time on top, a full-width Finish shift under them) */
  .chip button.small { white-space:nowrap; }
  @media (max-width:640px) {
    #roster .chip { display:flex; flex-wrap:wrap; align-items:center; width:100%; padding:10px 14px; gap:6px 10px; border-radius:16px; }
    #roster .chip button.small { flex:1 1 100%; }
  }
"""

_LOGIN_PASSWORD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>ClarixTech Watchdog - sign in</title>
<style>__STYLE____BACK_STYLE__</style>
</head>
<body>
<main style="max-width:26rem;margin-top:12vh">
  <div class="card">
    <h1>Sign in</h1>
    <p>Staff and the super user sign in here. An admin can sign in here from any device.</p>
    <label for="user">Name</label>
    <input id="user" type="text" autocomplete="username" spellcheck="false">
    <label for="pw">Password</label>
    <input id="pw" type="password" autocomplete="current-password" spellcheck="false">
    <button id="go" type="button">Sign in</button>
    <p id="message" role="status" aria-live="polite"></p>
    __BACK__
    __STAFF_WAY__
  </div>
</main>
<script>
  var user = document.getElementById("user"), pw = document.getElementById("pw"), message = document.getElementById("message"), go = document.getElementById("go");
  function signIn() {
    message.textContent = "";
    go.disabled = true;
    fetch("/control/session", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({user: user.value, password: pw.value}), credentials: "same-origin"})
      .then(function (reply) {
        if (reply.ok) {
          return reply.json().then(function (data) { pw.value = ""; location.href = (data && data.next === "/staff") ? "/staff" : "/control/panel"; }, function () { pw.value = ""; location.href = "/control/panel"; });
        }
        // The server says WHY for the two refusals that are not a wrong name or password (a staff sign-in on the wrong door, a lock with its wait); anything else keeps the old words.
        return reply.json().then(function (data) { return data; }, function () { return null; }).then(function (data) {
          var told = (reply.status === 403 || reply.status === 429) && data && typeof data.error === "string" && data.error;
          message.textContent = told || (reply.status === 429 ? "Too many wrong tries. Wait a few minutes and try again." : "That name or password was not accepted.");
          go.disabled = false;
        });
      })
      .catch(function () { message.textContent = "The server could not be reached."; go.disabled = false; });
  }
  go.addEventListener("click", signIn);
  pw.addEventListener("keydown", function (event) { if (event.key === "Enter") { signIn(); } });
</script>
</body>
</html>
"""

_PANEL_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>ClarixTech Watchdog - control</title>
<style>__STYLE__
__MATRIX_STYLE__
__ENCODERS_STYLE__
__PANEL_STYLE__
__IDLE_STYLE__</style>
</head>
<body>
<div class="shell">
<header class="topbar">
  <div class="mark" aria-hidden="true">__DOG__</div>
  <div class="brand"><span class="eyebrow">ClarixTech</span><h1>Watchdog control</h1></div>
  <div class="top-actions"><span class="who"><i></i>__WHO__</span><a class="btn" href="/">Back to the dashboard</a><button id="out" type="button" class="btn">Log out</button></div>
</header>
<main>
  <div id="banner" class="banner" hidden></div>
<!--ADMIN-->
  <section class="card" id="myshift">
    <div class="card-head"><span class="ico" data-ico="shift"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/></svg></span><div><h2>My shift</h2></div></div>
    <p id="myshift-line" role="status" aria-live="polite">Reading your shift ...</p>
    <button id="myshift-go" type="button" class="mx-btn ctl-btn" disabled aria-label="Start or finish my shift"><span id="myshift-word">...</span></button>
  </section>
<!--/ADMIN-->
<!--SUPER-->
  <section class="card" id="controls">
    <div class="card-head"><span class="ico" data-ico="controls"><svg viewBox="0 0 24 24"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg></span><div><h2>Controls</h2></div></div>
    <div class="node-strip" id="node-strip" role="status" aria-live="polite"></div>
    <div class="mx-groups">
      <div class="mx-group">
        <div class="mx-label">WHICH NODE SENDS THE ALERTS</div>
        <div class="ctl-pair">
          <button id="core" type="button" class="mx-btn ctl-btn" aria-label="Use Core"><span>CORE</span><span class="mx-word" id="word-core">checking ...</span></button>
          <button id="vps" type="button" class="mx-btn ctl-btn" aria-label="Use the VPS"><span>VPS</span><span class="mx-word" id="word-vps">checking ...</span></button>
        </div>
        <div class="ctl-note" id="note-node"></div>
      </div>
      <div class="mx-group">
        <div class="mx-label">ACCESS FOR USERS</div>
        <div class="ctl-pair">
          <button id="on" type="button" class="mx-btn ctl-btn" aria-label="Switch access ON"><span>ON</span><span class="mx-word" id="word-on">checking ...</span></button>
          <button id="off" type="button" class="mx-btn ctl-btn" aria-label="Switch access OFF"><span>OFF</span><span class="mx-word" id="word-off">checking ...</span></button>
        </div>
        <div class="ctl-note" id="note-access"></div>
      </div>
    </div>
    <p id="message" role="status" aria-live="polite"></p>
  </section>
<!--/SUPER-->
<!--SUPER-->
  <details class="card fold-card" id="maint-card">
    <summary><span class="ico" data-ico="maint"><svg viewBox="0 0 24 24"><path d="M14.5 6.5a4 4 0 0 0-5.2 5.2L4 17v3h3l5.3-5.3a4 4 0 0 0 5.2-5.2l-2.6 2.6-2.4-.6-.6-2.4z"/></svg></span><div><h2>Maintenance <span id="maint-count" class="sr"></span></h2></div></summary>
    <div class="card-body">
      <p id="maint-msg" role="status" aria-live="polite"></p>
      <ul class="maint-list" id="maint-list"></ul>
    </div>
  </details>
<!--/SUPER-->
__MATRIX_CARD__
__ENCODERS_CARD__
  <details class="card fold-card" id="staff" open>
    <summary><span class="ico" data-ico="staff"><svg viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><circle cx="17" cy="9" r="2.4"/><path d="M16 14.2c2.8.2 5 2.4 5 5.8"/></svg></span><div><h2>Staff <span id="slots" class="sr"></span></h2></div></summary>
    <div class="card-body">
    <p id="staffmsg" role="status" aria-live="polite"></p>
    <details id="sec-roster" class="section"><summary id="sum-roster">On shift now</summary>
      <div id="roster" class="chips"></div>
    </details>
    <details id="sec-failures" class="section" open><summary id="sum-failures">Open failures</summary>
      <div id="failures"></div>
    </details>
<!--SUPER-->
    <details id="sec-people" class="section"><summary id="sum-people">Staff</summary>
      <ul class="ppl-list" id="people"></ul>
    </details>
    <details id="sec-add" class="section"><summary>Add a staff member</summary>
    <div class="grid2">
      <div><label for="add-user">Username</label><input id="add-user" type="text" autocomplete="off" spellcheck="false" maxlength="24"><div class="hint">3 to 24 lowercase letters, digits, dots, dashes</div></div>
      <div><label for="add-display">Name shown to everyone</label><input id="add-display" type="text" autocomplete="off" maxlength="30"><div class="hint">What the dashboard shows when they are on shift</div></div>
      <div><label for="add-pass">First password</label><input id="add-pass" type="password" autocomplete="new-password" spellcheck="false"><div class="hint">At least 4 characters. A simple word or number is fine. Someone who will be an admin needs at least 12 characters.</div></div>
      <div><label for="add-pass2">Type it again</label><input id="add-pass2" type="password" autocomplete="new-password" spellcheck="false"><div class="hint">The same password, to be sure it was typed right</div></div>
    </div>
    <button id="add-go" type="button" class="small">Add staff member</button>
    </details>
    <details id="sec-reset" class="section"><summary>Reset a password</summary>
    <div class="grid2">
      <div><label for="reset-user">Person</label><select id="reset-user"></select></div>
      <div><label for="reset-pass">New password</label><input id="reset-pass" type="password" autocomplete="new-password" spellcheck="false"><div class="hint">Works for anyone, an admin too. For an admin it must be at least 12 characters, because an admin signs in from outside the office.</div></div>
      <div><label for="reset-pass2">Type it again</label><input id="reset-pass2" type="password" autocomplete="new-password" spellcheck="false"></div>
    </div>
    <button id="reset-go" type="button" class="small">Reset password</button>
    </details>
<!--/SUPER-->
    <details id="sec-done" class="section"><summary id="sum-done">Finished in the last 24 hours</summary>
      <div id="done"></div>
    </details>
    </div>
  </details>
  <details class="card fold-card" id="reports">
    <summary><span class="ico" data-ico="reports"><svg viewBox="0 0 24 24"><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9zM9 17v-4M12 17v-7M15 17v-5"/></svg></span><div><h2>Incident reports <span id="rep-count" class="sr"></span></h2></div></summary>
    <div class="card-body">
      <div class="rep-tools">
        <label for="rep-days" style="margin:0">Show the last</label>
        <select id="rep-days" aria-label="How far back to show"><option value="7">7 days</option><option value="30" selected>30 days</option><option value="90">90 days</option><option value="365">365 days</option></select>
        <button id="rep-refresh" type="button" class="btn quiet">Refresh</button>
      </div>
      <p id="rep-line" class="hint" role="status" aria-live="polite">Reading the reports ...</p>
      <details class="sub-fold" id="rep-fold-chart" open><summary>Failures during each person's shifts <span class="sum" id="rep-sum-chart"></span></summary>
        <div id="rep-chart" class="chart"></div>
        <p class="chart-note" id="rep-chart-note"></p>
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th scope="col">Person</th><th scope="col" class="num">Shifts</th><th scope="col" class="num">Hours on shift</th><th scope="col" class="num">Failures began on shift</th><th scope="col" class="num">Per 24 h on shift</th><th scope="col" class="num">Said on it</th><th scope="col" class="num">Marked done</th></tr></thead><tbody id="rep-people"></tbody></table></div>
      </details>
      <details class="sub-fold" id="rep-fold-list" open><summary>Every incident <span class="sum" id="rep-sum-list"></span></summary>
        <div id="rep-cats" class="chart" aria-label="Incidents by what went red"></div>
        <div id="rep-groups"></div>
      </details>
    </div>
  </details>
<!--SUPER-->
  <details class="card fold-card" id="latency">
    <summary><span class="ico" data-ico="latency"><svg viewBox="0 0 24 24"><path d="M3 12h4l3-8 4 16 3-8h4"/></svg></span><div><h2>Latency</h2><span class="sub sr" id="lat-sub"></span></div></summary>
    <div class="card-body">
      <div class="lat-kpis">
        <div class="lat-kpi tone-none" id="lat-k-trip"><small>Round trip</small><b><span id="lat-trip">-</span><i id="lat-trip-unit"></i></b><span class="lat-word" id="lat-trip-word">Reading ...</span><div class="lat-spark" id="lat-spark" aria-hidden="true"></div></div>
        <div class="lat-kpi tone-none" id="lat-k-step"><small>Studios in step</small><b><span id="lat-step">-</span><i id="lat-step-of"></i></b><span class="lat-word" id="lat-step-word">Reading ...</span></div>
        <div class="lat-kpi tone-none"><small>Quietest studio</small><b id="lat-slow-name">-</b><span class="lat-word" id="lat-slow-age">Reading ...</span></div>
      </div>
      <div class="lat-studios" id="studios"></div>
    </div>
  </details>
<!--/SUPER-->
</main>
</div>
__IDLE_HTML__
<script>
__IDLE_SCRIPT__
//@@SUPER
  var messageBox = document.getElementById("message");
  var lastState = null, pressedKey = "", working = false;
  function say(text, bad) { messageBox.textContent = text; messageBox.style.color = bad ? "var(--bad)" : "var(--good)"; }
  // ---- The four control buttons, in the matrix card's look (his request, 2026-11-16): in each pair the value in force is the red ACTIVE button and the other says "not active".
  // Two nodes that disagree are shown in orange on BOTH buttons (neither is called active) and stay pressable, which is how a disagreement is repaired. An active button is locked
  // only while both nodes agree: with the other node out of reach, pressing it is what repairs that node later. The word is printed, so colour is never the only signal.
  // ctlButtonState is pure: it touches nothing on the page. ----
  function ctlButtonState(key, mine, peer, ctx) {
    var look;
    if (!mine) { return {state: "unavailable", word: "checking ...", disabled: true}; }
    var theirs = peer && peer.reachable && peer.value ? peer.value : "";
    if (theirs && theirs !== mine) { look = {state: "error", word: "nodes disagree", disabled: false}; }
    else if (key === mine) { look = {state: "active", word: "ACTIVE", disabled: !!theirs}; }
    else { look = {state: "inactive", word: "not active", disabled: false}; }
    if (ctx && ctx.working) { return ctx.pressed === key ? {state: "switching", word: "SWITCHING ...", disabled: true} : {state: look.state, word: look.word, disabled: true}; }
    return look;
  }
  function ctlValue(value) { return value ? String(value).toUpperCase() : ""; }
  function ctlNote(mine, peer, what) {
    if (!mine) { return ""; }
    if (peer.reachable && peer.value && peer.value !== mine) { return "The nodes disagree about " + what + ": this one says " + mine + ", the other says " + peer.value + ". Press a button to bring both in line."; }
    return peer.reachable ? "" : "The other node was not reached. A press is applied to it when it is back.";
  }
  var CTL_PRESSED = {use_core: "CORE", use_vps: "VPS", on: "ON", off: "OFF"};
  function ctlPaint(id, look) {
    var button = document.getElementById(id);
    button.className = "mx-btn ctl-btn mx-" + look.state;
    button.disabled = look.disabled;
    button.setAttribute("aria-pressed", look.state === "active" ? "true" : "false");
    document.getElementById("word-" + id).textContent = look.word;
  }
  function paintControls(state) {
    var mine = state && state.self, theirs = state && state.peer, up = !!(theirs && theirs.reachable);
    var ctx = {working: working, pressed: CTL_PRESSED[pressedKey] || ""};
    var node = {mine: mine ? ctlValue(mine.preferred) : "", peer: {reachable: up, value: up ? ctlValue(theirs.preferred) : ""}};
    var access = {mine: mine ? ctlValue(mine.access) : "", peer: {reachable: up, value: up ? ctlValue(theirs.access) : ""}};
    ctlPaint("core", ctlButtonState("CORE", node.mine, node.peer, ctx));
    ctlPaint("vps", ctlButtonState("VPS", node.mine, node.peer, ctx));
    ctlPaint("on", ctlButtonState("ON", access.mine, access.peer, ctx));
    ctlPaint("off", ctlButtonState("OFF", access.mine, access.peer, ctx));
    document.getElementById("note-node").textContent = ctlNote(node.mine, node.peer, "who sends the alerts");
    document.getElementById("note-access").textContent = ctlNote(access.mine, access.peer, "access") || (access.mine === "OFF" ? "Users see the unavailable page and get no alerts. You still do." : "");
    document.getElementById("out").disabled = working;
  }
  function busy(on) { working = on; if (!on) { pressedKey = ""; } paintControls(lastState); }
//@@END
  function api(path, options) {
    return fetch(path, Object.assign({credentials: "same-origin", headers: {"Content-Type": "application/json"}}, options)).then(function (reply) {
      if (reply.status === 401) { location.replace(HOME_URL); throw new Error("sign in"); }
      return reply.json().then(function (data) { return {status: reply.status, data: data}; });
    });
  }
  function el(tag, text, className) { var node = document.createElement(tag); if (text !== undefined) { node.textContent = text; } if (className) { node.className = className; } return node; }
__FINISHED_SCRIPT__
//@@SUPER
  // Which nodes are up (his request, 2026-11-23). Pure text builder, then the strip: each node's name, online or not reached, and which one is sending alerts. Text only.
  function nodePillText(info, reachable) {
    var name = info.node || "the other node";
    if (!reachable) { return name + " not reached" + (info.reason ? ": " + info.reason : ""); }
    return name + " online" + (info.alerting_now ? ", sending alerts" : "");
  }
  function renderNodeStrip(mine, theirs) {
    var strip = document.getElementById("node-strip");
    strip.textContent = "";
    [[mine, true], [theirs, !!theirs.reachable]].forEach(function (pair) {
      var pill = el("span", undefined, "node-pill " + (pair[1] ? "up" : "down")), dot = el("span", undefined, "node-dot");
      dot.setAttribute("aria-hidden", "true");
      pill.appendChild(dot);
      pill.appendChild(el("span", nodePillText(pair[0], pair[1])));
      strip.appendChild(pill);
    });
  }
  // ---- Latency (his request, 2026-11-23: "give some life into the latency, good analytics reporting and liquid glass"). latencyModel is PURE (it touches nothing on the page): it turns what the two
  // nodes heard into the rows, the key figures and the verdict. renderLatency draws them, updating the same bars in place so they glide to their new length instead of jumping. Text only. ----
  var LAT_SCALE_S = 60, LAT_SYNC_S = 2, LAT_SKEW_S = 10, LAT_HISTORY = 36;
  var latHistory = [], latParts = {}, latNames = "";
  function latVerdict(ms) {
    if (ms === null) { return {word: "Not measured", tone: "none"}; }
    if (ms < 150) { return {word: "Fast", tone: "good"}; }
    if (ms < 400) { return {word: "Fine", tone: "ok"}; }
    return {word: "Slow", tone: "bad"};
  }
  function latencyModel(mine, theirs) {
    var names = {}, rows = [];
    Object.keys(mine.studios || {}).forEach(function (name) { names[name] = 1; });
    Object.keys(theirs.studios || {}).forEach(function (name) { names[name] = 1; });
    Object.keys(names).sort().forEach(function (name) {
      var a = ago(mine, (mine.studios || {})[name]), b = theirs.reachable ? ago(theirs, (theirs.studios || {})[name]) : null, diff = a === null || b === null ? null : b - a, state, text;
      if (diff === null) { state = "missing"; text = a === null ? "Not heard here" : (theirs.reachable ? "No copy on the other node" : "Other node not reached"); }
      else if (Math.abs(diff) <= LAT_SYNC_S) { state = "sync"; text = "In step"; }
      else { state = Math.abs(diff) <= LAT_SKEW_S ? "skew" : "off"; text = "Other node " + Math.abs(diff).toFixed(1) + " s " + (diff >= 0 ? "behind" : "ahead"); }
      rows.push({name: name, a: a, b: b, diff: diff, state: state, text: text});
    });
    var slowest = null;
    rows.forEach(function (row) { if (row.a !== null && (slowest === null || row.a > slowest.a)) { slowest = row; } });
    var trip = theirs.reachable && typeof theirs.round_trip_ms === "number" && isFinite(theirs.round_trip_ms) ? theirs.round_trip_ms : null;
    return {rows: rows, total: rows.length, inStep: rows.filter(function (row) { return row.state === "sync"; }).length, slowest: slowest ? {name: slowest.name, age: slowest.a} : null, trip: trip, verdict: latVerdict(trip)};
  }
  function latSummary(model) {
    var trip = model.trip === null ? "Round trip not measured" : "Round trip " + Math.round(model.trip) + " ms (" + model.verdict.word.toLowerCase() + ")";
    return model.total ? trip + ", " + model.inStep + " of " + model.total + (model.total === 1 ? " studio" : " studios") + " in step" : trip;
  }
  function latSecondsText(value) { return value === null ? "-" : value.toFixed(1) + " s"; }
  function latWidth(value) { return value === null ? 0 : Math.max(2, Math.min(100, value / LAT_SCALE_S * 100)); }
  function latBarRow(label, other) {
    var row = el("div", undefined, "lat-bar-row"), track = el("div", undefined, "lat-track"), fill = el("i", undefined, "lat-fill" + (other ? " other" : "")), value = el("span", "-", "lat-val");
    track.setAttribute("role", "img");
    track.appendChild(fill);
    row.appendChild(el("small", label));
    row.appendChild(track);
    row.appendChild(value);
    return {row: row, track: track, fill: fill, value: value};
  }
  function latPaintBar(bar, name, label, value) {
    bar.fill.style.width = latWidth(value).toFixed(1) + "%";
    bar.value.textContent = latSecondsText(value);
    bar.track.setAttribute("aria-label", name + ", " + label + ": " + (value === null ? "no reading" : value.toFixed(1) + " seconds ago"));
  }
  function latSpark(box) {
    var top = latHistory.reduce(function (most, ms) { return Math.max(most, ms); }, 0), bottom = latHistory.reduce(function (least, ms) { return Math.min(least, ms); }, top);
    box.textContent = "";
    latHistory.forEach(function (ms) {
      var bar = el("i");
      bar.style.height = (top === bottom ? 55 : 18 + 82 * (ms - bottom) / (top - bottom)).toFixed(0) + "%";
      box.appendChild(bar);
    });
  }
  function latTone(box, tone) { box.className = "lat-kpi tone-" + tone; }
  function renderLatency(mine, theirs) {
    var model = latencyModel(mine, theirs), stage = document.getElementById("studios");
    document.getElementById("lat-sub").textContent = latSummary(model);
    document.getElementById("lat-trip").textContent = model.trip === null ? "-" : String(Math.round(model.trip));
    document.getElementById("lat-trip-unit").textContent = model.trip === null ? "" : " ms";
    document.getElementById("lat-trip-word").textContent = model.trip === null ? (theirs.reachable ? "Not measured yet" : "Other node not reached") : model.verdict.word;
    latTone(document.getElementById("lat-k-trip"), model.verdict.tone);
    if (model.trip !== null) { latHistory.push(model.trip); if (latHistory.length > LAT_HISTORY) { latHistory.shift(); } }
    latSpark(document.getElementById("lat-spark"));
    document.getElementById("lat-step").textContent = model.total ? String(model.inStep) : "-";
    document.getElementById("lat-step-of").textContent = model.total ? " / " + model.total : "";
    document.getElementById("lat-step-word").textContent = !model.total ? "No studio heard yet" : (model.inStep === model.total ? "Both nodes agree" : "A node is behind on " + (model.total - model.inStep) + (model.total - model.inStep === 1 ? " studio" : " studios"));
    latTone(document.getElementById("lat-k-step"), !model.total ? "none" : (model.inStep === model.total ? "good" : "ok"));
    document.getElementById("lat-slow-name").textContent = model.slowest ? model.slowest.name : "-";
    document.getElementById("lat-slow-age").textContent = model.slowest ? latSecondsText(model.slowest.age) + " since it last reported" : "No studio heard yet";
    var names = model.rows.map(function (row) { return row.name; }).join("|");
    if (names !== latNames) {                                   // the set of studios changed (or this is the first look): build the cards once, then only update them
      latNames = names;
      latParts = {};
      stage.textContent = "";
      model.rows.forEach(function (row) {
        var card = el("div", undefined, "lat-studio"), head = el("div", undefined, "lat-head"), chip = el("span", "", "lat-chip"), here = latBarRow("This node", false), there = latBarRow("Other node", true);
        head.appendChild(el("b", row.name, "lat-name"));
        head.appendChild(chip);
        card.appendChild(head);
        card.appendChild(here.row);
        card.appendChild(there.row);
        stage.appendChild(card);
        latParts[row.name] = {chip: chip, here: here, there: there};
      });
    }
    model.rows.forEach(function (row) {
      var part = latParts[row.name];
      part.chip.className = "lat-chip " + row.state;
      part.chip.textContent = row.text;
      latPaintBar(part.here, row.name, "this node", row.a);
      latPaintBar(part.there, row.name, "the other node", row.b);
    });
  }
  function ago(node, seen) { return seen && node.server_time_utc ? Math.max(0, (Date.parse(node.server_time_utc) - Date.parse(seen)) / 1000) : null; }
  function render(state) {
    lastState = state;
    paintControls(state);
    if (state.staff) { renderStaff(state.staff); }
    mxShow(!!(state.matrix && state.matrix.available));
    var mine = state.self, theirs = state.peer;
    renderNodeStrip(mine, theirs);
    var banner = document.getElementById("banner");
    banner.hidden = !(mine.access === "off");
    banner.textContent = mine.access === "off" ? "Access is OFF: users see the unavailable page and get no alerts. You still do." : "";
    renderLatency(mine, theirs);
  }
//@@END
  var staffNotes = {};
  function staffSay(text, bad) { var box = document.getElementById("staffmsg"); box.textContent = text; box.style.color = bad ? "var(--bad)" : "var(--good)"; }
  function staffTime(iso) { var moment = new Date(iso); return isNaN(moment.getTime()) ? "?" : moment.toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: "Africa/Lagos"}) + " WAT"; }
//@@SUPER
  function staffAct(payload, after) {
    staffSay("Working ...", false);
    api("/control/panel/staff", {method: "POST", body: JSON.stringify(payload)}).then(function (result) {
      if (result.data.ok) { staffSay("Done.", false); renderStaff(result.data, true); if (after) { after(); } }
      else { staffSay(result.data.error || "That did not work.", true); }
    }).catch(function () { staffSay("The server could not be reached.", true); });
  }
  function renderRoster(view) {
    var box = document.getElementById("roster");
    box.textContent = "";
    if (!view.roster.length) { box.appendChild(el("p", "Nobody is on shift.")); return; }
    view.roster.forEach(function (item) {
      var chip = el("span", item.display, "chip");
      chip.appendChild(el("small", staffTime(item.since)));
      if (item.long) { chip.appendChild(el("small", "over 48 hours", "tag")); }
      var finish = el("button", "Finish shift", "small quiet");
      finish.type = "button";
      finish.addEventListener("click", function () { staffAct({action: "finish_shift", username: item.username}); });
      chip.appendChild(finish);
      box.appendChild(chip);
    });
  }
  // ---- Staff (his request, 2026-11-23: "too noisy, no style, it should be staff not people"). One quiet glass card per person: an initial, the name and username, and only what is worth saying
  // (ADMIN, ON SHIFT, DISABLED; an ordinary active staff member says nothing). Start shift is the one visible action; the rest (make admin or staff, set password, disable, delete) sit behind
  // Manage, which stays open across the refresh once opened. Every button and every confirmation is the one the earlier layouts had. Text only. ----
  var pplManage = {};
  function pplPill(text, kind) { return el("span", text, "pill " + kind); }
  function renderPeople(view) {
    var list = document.getElementById("people"), signature = JSON.stringify(view.people);
    if (list._pplSignature === signature) { return; }          // nothing new: the list is not redrawn, so an open Manage is never closed by the refresh
    list._pplSignature = signature;
    list.textContent = "";
    view.people.forEach(function (person) {
      var isAdmin = person.role === "admin";
      var card = el("li", undefined, "ppl-card" + (person.on_shift ? " is-on" : "") + (person.active ? "" : " is-off") + (isAdmin ? " is-admin" : ""));
      var avatar = el("span", String(person.display || person.username || "?").charAt(0).toUpperCase(), "ppl-avatar"), main = el("div", undefined, "ppl-main"), line = el("div", undefined, "ppl-line");
      var side = el("div", undefined, "ppl-side"), actions = el("div", undefined, "ppl-actions"), manage = el("button", "Manage", "small quiet");
      avatar.setAttribute("aria-hidden", "true");
      line.appendChild(el("b", person.display, "ppl-name"));
      line.appendChild(el("span", person.username, "ppl-user"));
      main.appendChild(line);
      var tags = el("div", undefined, "ppl-tags");
      if (isAdmin) { tags.appendChild(pplPill("ADMIN", "pill-admin")); }
      if (!person.active) { tags.appendChild(pplPill("DISABLED", "pill-amber")); } else if (person.on_shift) { tags.appendChild(pplPill("ON SHIFT", "pill-good")); }
      if (tags.children.length) { main.appendChild(tags); }
      if (person.active && !person.on_shift) {
        var start = el("button", "Start shift", "small");
        start.type = "button";
        start.addEventListener("click", function () { staffAct({action: "start_shift", username: person.username}); });
        side.appendChild(start);
      }
      var open = pplManage[person.username] === true;
      manage.type = "button";
      manage.setAttribute("aria-expanded", open ? "true" : "false");
      manage.setAttribute("aria-label", "Manage " + person.display);
      actions.hidden = !open;
      manage.addEventListener("click", function () {
        pplManage[person.username] = actions.hidden;          // the state AFTER this press
        actions.hidden = !actions.hidden;
        manage.setAttribute("aria-expanded", actions.hidden ? "false" : "true");
      });
      side.appendChild(manage);
      if (person.active) {
        // His request (2026-11-16): an admin signs in from any device and has a smaller control page; only he makes or unmakes one.
        var role = el("button", isAdmin ? "Make staff" : "Make admin", "small quiet");
        role.type = "button";
        role.addEventListener("click", function () {
          var ask = isAdmin ? "Take the admin role from " + person.display + "? They stay a staff person and lose the control page at once."
                            : "Make " + person.display + " an admin? An admin can sign in from any device (their password must be at least 12 characters there) and use the shift, matrix, encoder and report doors. They cannot add, delete, reset or change anyone, or switch access.";
          if (confirm(ask)) { staffAct({action: isAdmin ? "make_staff" : "make_admin", username: person.username}); }
        });
        actions.appendChild(role);
        // His request (2026-11-17): the super user sets a password for anyone from here, an admin too. It takes him to the Reset a password section with this person picked.
        var setPassword = el("button", "Set password", "small quiet");
        setPassword.type = "button";
        setPassword.addEventListener("click", function () {
          document.getElementById("reset-user").value = person.username;
          document.getElementById("sec-reset").open = true;
          var box = document.getElementById("reset-pass");
          box.scrollIntoView({block: "center"});
          box.focus();
        });
        actions.appendChild(setPassword);
        var disable = el("button", "Disable", "small quiet");
        disable.type = "button";
        disable.addEventListener("click", function () {
          if (confirm("Disable " + person.display + "? They are signed out at once and lose their place. Their history stays.")) { staffAct({action: "disable_person", username: person.username}); }
        });
        actions.appendChild(disable);
      }
      var remove = el("button", "Delete", "small quiet danger");
      remove.type = "button";
      remove.addEventListener("click", function () {
        if (confirm("Delete " + person.display + "? This cannot be undone. They are signed out at once and their shift ends. Their history stays, and the name can be used again.")) { staffAct({action: "delete_person", username: person.username}); }
      });
      actions.appendChild(remove);
      card.appendChild(avatar);
      card.appendChild(main);
      card.appendChild(side);
      card.appendChild(actions);
      list.appendChild(card);
    });
  }
//@@END
  // A length of time written as the weekly report writes it: 45s, 4m 12s, 1h 05m.
  function staffSpan(seconds) {
    var whole = Math.round(seconds);
    if (whole < 60) { return whole + "s"; }
    if (whole < 3600) { return Math.floor(whole / 60) + "m " + ("0" + (whole % 60)).slice(-2) + "s"; }
    return Math.floor(whole / 3600) + "h " + ("0" + Math.floor((whole % 3600) / 60)).slice(-2) + "m";
  }
  // Who said "I am on it", with the length of time after the red. A press whose time could not be measured has after_s null and is shown without one, never as 0s.
  function staffSeen(item) { return item.display + " at " + staffTime(item.at) + (item.after_s !== null ? " (" + staffSpan(item.after_s) + " after the red)" : ""); }
//@@SUPER
  function renderFailures(view) {
    var list = document.getElementById("failures");
    list.textContent = "";
    if (!view.failures.length) { list.appendChild(el("p", "No open failures.")); return; }
    view.failures.forEach(function (failure) {
      var box = el("div", undefined, "item");
      box.appendChild(el("p", failure.display + ": " + failure.cause + (failure.latest_cause !== failure.cause ? " (latest: " + failure.latest_cause + ")" : ""), "strong"));
      box.appendChild(el("p", "Red at " + staffTime(failure.first_at) + ", " + failure.alarms + (failure.alarms === 1 ? " alarm" : " alarms") + (failure.alarms > 1 ? ", the last at " + staffTime(failure.last_at) : "") + "."));
      // Nothing to assign by hand (his words, 2026-11-08): the system gives a critical alert to everyone on shift. He sees who holds it and who said they are on it, and he can still mark it Done.
      box.appendChild(el("p", failure.people.length ? "With " + failure.people.map(function (person) { return person.display; }).join(", ") + "." : "Nobody has it yet."));
      var seen = failure.seen || [];
      box.appendChild(el("p", seen.length ? "On it: " + seen.map(function (item) { return staffSeen(item); }).join("; ") + "." : "Nobody has said they are on it yet."));
      var note = el("input");
      note.type = "text"; note.maxLength = 200; note.placeholder = "A short note (optional)"; note.value = staffNotes[failure.fid] || "";
      note.setAttribute("aria-label", "Note for " + failure.display);
      note.addEventListener("input", function () { staffNotes[failure.fid] = note.value; });
      var done = el("button", "Mark done", "small quiet");
      done.type = "button";
      done.addEventListener("click", function () { staffAct({action: "done", fid: failure.fid, note: note.value}, function () { delete staffNotes[failure.fid]; }); });
      box.appendChild(note);
      box.appendChild(done);
      list.appendChild(box);
    });
  }
//@@END
  // ---- Long sections fold away (his standing rule): a native details/summary with the one-line status in the summary; the urgent one (open failures) is open ----
  function rosterSummary(names) { return "On shift now: " + (names.length ? names.join(", ") : "nobody"); }
  function failuresSummary(count) { return "Open failures: " + (count ? count : "none"); }
  function doneSummary(count) { return "Finished in the last 24 hours: " + (count ? count : "none"); }
//@@SUPER
  function peopleSummary(people) {
    var active = people.filter(function (person) { return person.active; }).length, on = people.filter(function (person) { return person.on_shift; }).length;
    return "Staff: " + active + " active, " + on + " on shift";
  }
//@@END
  // true = open it, false = fold it, null = leave it as the person left it. First look: open only if something is urgent. After that: only when there is MORE that is urgent than before.
  function urgentOpen(previous, current) {
    if (previous === null) { return current > 0; }
    return current > previous ? true : null;
  }
  var urgentSeen = null;
//@@SUPER
  function renderStaff(view, force) {
    document.getElementById("slots").textContent = "(" + view.slots.active + " of " + view.slots.max + " places used)";
    document.getElementById("sum-roster").textContent = rosterSummary(view.roster.map(function (item) { return item.display; }));
    document.getElementById("sum-failures").textContent = failuresSummary(view.failures.length);
    document.getElementById("sum-people").textContent = peopleSummary(view.people);
    document.getElementById("sum-done").textContent = doneSummary(view.done.length);
    var wanted = urgentOpen(urgentSeen, view.failures.length);
    if (wanted !== null) { document.getElementById("sec-failures").open = wanted; }
    urgentSeen = view.failures.length;
    renderRoster(view);
    renderPeople(view);
    var typing = document.activeElement && document.getElementById("failures").contains(document.activeElement);
    if (force || !typing) { renderFailures(view); }
    var select = document.getElementById("reset-user"), keep = select.value;
    select.textContent = "";
    view.people.forEach(function (person) {
      if (!person.active) { return; }
      var option = el("option", person.display + " (" + person.username + ")" + (person.role === "admin" ? " - admin" : ""));
      option.value = person.username;
      select.appendChild(option);
    });
    if (keep) { select.value = keep; }
    renderFinished(document.getElementById("done"), view.done, staffTime, function (by) { return by === "super" ? "you" : by; });
  }
//@@END
  // ---- Incident reports (his request, 2026-11-16). Everything is set with textContent. A fact nobody recorded reads "not recorded", never "none": the clip of a failure from before the clip
  // was kept, a press whose time is dated before the red. A finished failure with no note says so. ----
  function repClock(iso, zone) {
    var moment = new Date(iso);
    return isNaN(moment.getTime()) ? "?" : moment.toLocaleString("en-US", {weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: zone});
  }
  function repTimes(iso) { return repClock(iso, "America/New_York") + " New York, " + repClock(iso, "Africa/Lagos") + " WAT"; }
  function repAfter(seconds) { return seconds === null || seconds === undefined ? "" : " (" + staffSpan(seconds) + " after the red)"; }
  function repClipText(report) { return report.clips && report.clips.length ? report.clips.join("; ") : "Not recorded (the clip was first kept on 16 Nov 2026, or the playout did not report a title)"; }
  function repNoteText(report) { return !report.done ? "Not finished yet." : (report.done.note ? report.done.note : "No note was written."); }
  // What the person who finished it chose in the resolve form (the list's own words). "Not stated" is a finish with no answer: one from before the form had these choices, or one the super user left out.
  // The table cell: the cause the person chose, or a dash (open, or a finish with no answer). Never blank, never "null".
  function repFoundText(report) { return report.done && report.done.cause ? report.done.cause : "-"; }
  function repAnswerText(report, which) { return !report.done ? "Not finished yet." : (report.done[which] ? report.done[which] : "Not stated"); }
  // The width of a bar, as a percentage of the longest one (0 stays 0; any count above 0 is at least a visible sliver).
  function repBarPct(count, top) { return !top ? 0 : (count > 0 ? Math.max(4, Math.round(count / top * 100)) : 0); }
  // Failures per 24 hours on shift, so people with different hours can be compared fairly; nothing for under an hour on shift (a rate over minutes would be made up).
  function repPerDayText(person) { return person.per_day === null || person.per_day === undefined ? "-" : String(person.per_day); }
  function repOnShiftText(report) { return report.on_shift && report.on_shift.length ? report.on_shift.join(", ") : "Nobody"; }
  function repLengthText(report) { return report.done && report.done.after_s !== null && report.done.after_s !== undefined ? staffSpan(report.done.after_s) : "-"; }
  var repOpen = {};
  function repChart(people) {
    var box = document.getElementById("rep-chart"), top = people.reduce(function (most, person) { return Math.max(most, person.failures); }, 0);
    box.textContent = "";
    people.forEach(function (person) {
      var row = el("div", undefined, "bar-row"), track = el("div", undefined, "bar-track"), fill = el("div", undefined, "bar-fill"), value = el("div", String(person.failures), "bar-val");
      fill.style.width = repBarPct(person.failures, top) + "%";
      track.appendChild(fill);
      track.setAttribute("role", "img");
      track.setAttribute("aria-label", person.display + ": " + person.failures + (person.failures === 1 ? " failure" : " failures") + " began during their shifts");
      value.appendChild(el("small", person.hours + " h on shift"));
      row.appendChild(el("div", person.display, "bar-name"));
      row.appendChild(track);
      row.appendChild(value);
      box.appendChild(row);
    });
  }
  function repPeopleTable(people) {
    var body = document.getElementById("rep-people");
    body.textContent = "";
    people.forEach(function (person) {
      var line = el("tr");
      line.appendChild(el("th", person.display)); line.lastChild.scope = "row";
      [person.shifts, person.hours, person.failures, repPerDayText(person), person.on_it, person.done].forEach(function (value) { line.appendChild(el("td", String(value), "num")); });
      body.appendChild(line);
    });
  }
  function repFacts(report) {
    var seen = report.on_it || [];
    return [
      ["What went red", report.cause + (report.latest_cause !== report.cause ? " (latest: " + report.latest_cause + ")" : "")],
      ["Clip playing", repClipText(report)],
      ["Went red", repTimes(report.red_at) + ". " + report.alarms + (report.alarms === 1 ? " alarm" : " alarms") + (report.alarms > 1 ? ", the last at " + repClock(report.last_alarm_at, "America/New_York") + " New York" : "") + "."],
      ["On shift when it went red", repOnShiftText(report)],
      ["Held by", report.assigned.length ? report.assigned.join(", ") : "Nobody"],
      ["On it", seen.length ? seen.map(function (item) { return item.display + " at " + repClock(item.at, "America/New_York") + " New York" + repAfter(item.after_s); }).join("; ") : "Nobody said they were on it"],
      ["Finished", report.done ? report.done.by + ", " + repTimes(report.done.at) + repAfter(report.done.after_s) : "Not finished yet"],
      ["Cause found", repAnswerText(report, "cause")],
      ["What they did", repAnswerText(report, "fix")],
      ["What they wrote", repNoteText(report)]
    ];
  }
__INCIDENT_SCRIPT__
  function renderReports(data) {
    document.getElementById("rep-count").textContent = "(" + data.open + " open, " + data.done + " done)";
    document.getElementById("rep-line").textContent = data.total ? "Showing " + data.shown + " of " + data.total + " in the last " + data.days + (data.days === 1 ? " day" : " days") + "." + (data.more ? " Older ones in this window are not listed; pick a shorter window to see them." : "") : "No failures in the last " + data.days + (data.days === 1 ? " day" : " days") + ".";
    var people = data.by_person || [];
    repChart(people);
    repPeopleTable(people);
    document.getElementById("rep-sum-chart").textContent = people.length ? mxCountWord(people.length, "person", "people") : "no shifts in this window";
    document.getElementById("rep-chart-note").textContent = people.length ? "A failure counts for everyone who was on shift when it began, so two people on together share it. Hours on shift differ: compare the per-24-hours column too." : "";
    document.getElementById("rep-sum-list").textContent = data.total ? mxCountWord(data.total, "incident", "incidents") : "";
    renderIncidentGroups(data.reports);
  }
  function mxCountWord(count, one, many) { return count + " " + (count === 1 ? one : many); }
  function loadReports() {
    api("/control/panel/reports?days=" + encodeURIComponent(document.getElementById("rep-days").value), {method: "GET"}).then(function (result) {
      if (result.data && result.data.ok) { renderReports(result.data); }
      else { document.getElementById("rep-line").textContent = "The reports could not be read just now."; }
    }).catch(function () { document.getElementById("rep-line").textContent = "The reports could not be read just now."; });
  }
  document.getElementById("rep-days").addEventListener("change", loadReports);
  document.getElementById("rep-refresh").addEventListener("click", loadReports);
//@@SUPER
  function field(id) { return document.getElementById(id).value; }
  // A password is typed twice (his request, 2026-11-17) so a slip is caught here, before anything is sent. Pure: it touches nothing on the page. The second box never leaves the page.
  function passwordAgainProblem(first, again) {
    if (first === "" && again === "") { return ""; }
    if (again === "") { return "Type the password again in the second box."; }
    return first === again ? "" : "The two passwords are not the same. Nothing was saved.";
  }
  document.getElementById("add-go").addEventListener("click", function () {
    var mismatch = passwordAgainProblem(field("add-pass"), field("add-pass2"));
    if (mismatch) { staffSay(mismatch, true); return; }
    staffAct({action: "add_person", username: field("add-user").trim().toLowerCase(), display: field("add-display").trim(), password: field("add-pass")},
             function () { ["add-user", "add-display", "add-pass", "add-pass2"].forEach(function (id) { document.getElementById(id).value = ""; }); });
  });
  document.getElementById("reset-go").addEventListener("click", function () {
    var mismatch = passwordAgainProblem(field("reset-pass"), field("reset-pass2"));
    if (mismatch) { staffSay(mismatch, true); return; }
    staffAct({action: "reset_password", username: field("reset-user"), password: field("reset-pass")}, function () { ["reset-pass", "reset-pass2"].forEach(function (id) { document.getElementById(id).value = ""; }); });
  });
  function load() { api("/control/panel/state", {method: "GET"}).then(function (result) { render(result.data); }).catch(function () {}); }
  function press(action, confirmText) {
    if (confirmText && !confirm(confirmText)) { return; }
    pressedKey = action; busy(true); say("Working ...", false);
    api("/control/panel/act", {method: "POST", body: JSON.stringify({action: action})}).then(function (result) {
      var data = result.data;
      say((data.messages || [data.error || "No answer."]).join(" "), !data.ok);
      if (data.self) { render(data); }
    }).catch(function () { say("The server could not be reached.", true); }).then(function () { busy(false); });
  }
  document.getElementById("off").addEventListener("click", function () { press("off", "Switch access OFF? Users lose the dashboard and all alerts; everyone except you."); });
  document.getElementById("on").addEventListener("click", function () { press("on", ""); });
  document.getElementById("core").addEventListener("click", function () { press("use_core", ""); });
  document.getElementById("vps").addEventListener("click", function () { press("use_vps", ""); });
  document.getElementById("out").addEventListener("click", function () { fetch("/control/logout", {method: "POST", credentials: "same-origin"}).then(function () { location.href = "/control/login"; }); });
//@@END
//@@SUPER
  // ---- Maintenance (his request, 2026-11-22; the unpublished design notes): the super user switches ONE playout's alarms off while working on it, and back on. The server refuses anyone else
  // (an admin gets 403), so hiding this card from an admin is a convenience, never the lock. Everything below is text only; the pure helpers touch nothing on the page. ----
  var maintBusy = false, maintOpened = false, maintRows = [];
  function maintCountText(count) { return count === 0 ? "none" : count + " in maintenance"; }
  function maintConfirmText(name) { return "Put " + name + " into maintenance? Its alarms, siren, e-mails and staff failures stop for this playout until you switch maintenance off. Nothing switches it off by itself."; }
  function maintPeerText(peer) { return peer === "updated" ? "Both nodes were updated." : (peer === "not_reached" ? "The other node was not reached. It takes the change over by itself when it is back." : ""); }
  function maintSay(text, bad) { var box = document.getElementById("maint-msg"); box.textContent = text; box.style.color = bad ? "var(--bad)" : "var(--good)"; }
  function renderMaintenance(rows) {
    maintRows = rows;
    var list = document.getElementById("maint-list"), count = 0;
    list.textContent = "";
    rows.forEach(function (row) {
      if (row.on) { count += 1; }
      var item = el("li", undefined, "maint-row" + (row.on ? " is-on" : ""));
      item.appendChild(el("span", row.name, "maint-name"));
      item.appendChild(el("span", row.on ? "IN MAINTENANCE" : "WATCHED", "pill " + (row.on ? "pill-maint" : "pill-good")));
      var button = el("button", row.on ? "End maintenance" : "Start maintenance", "small");
      button.type = "button";
      button.disabled = maintBusy;
      button.setAttribute("aria-label", (row.on ? "End maintenance for " : "Start maintenance for ") + row.name);
      button.addEventListener("click", function () { maintPress(row); });
      item.appendChild(button);
      list.appendChild(item);
    });
    document.getElementById("maint-count").textContent = "(" + maintCountText(count) + ")";
    document.getElementById("maint-card").className = "card fold-card" + (count ? " maint-live" : "");          // the whole card turns water red while any playout is in maintenance
    if (count && !maintOpened) { document.getElementById("maint-card").open = true; }   // opened once when something is already in maintenance, so it cannot be forgotten
    maintOpened = true;
  }
  function loadMaintenance() {
    api("/control/panel/maintenance", {method: "GET"}).then(function (result) { if (result.data && result.data.ok) { renderMaintenance(result.data.rows); } }).catch(function () {});
  }
  function maintPress(row) {
    if (maintBusy) { return; }
    var turnOn = !row.on;
    if (turnOn && !confirm(maintConfirmText(row.name))) { return; }
    maintBusy = true; renderMaintenance(maintRows); maintSay("Working ...", false);
    api("/control/panel/maintenance", {method: "POST", body: JSON.stringify({endpoint_id: row.endpoint_id, on: turnOn, confirm: turnOn})}).then(function (result) {
      var data = result.data;
      if (!data || !data.ok) { maintSay((data && data.error) || "No answer.", true); return; }
      maintSay((turnOn ? row.name + " is in maintenance. Its alarms are off. " : row.name + " is watched again. ") + (data.changed ? "" : "It was already like that. ") + maintPeerText(data.peer), false);
      maintRows = data.rows;
    }).catch(function () { maintSay("The server could not be reached.", true); }).then(function () { maintBusy = false; renderMaintenance(maintRows); });
  }
//@@END
//@@ADMIN
  // ---- The ADMIN page (his request, 2026-11-16): the same look, but only what an admin may do. Everything it shows comes from /control/panel/me, which answers 401 the moment the admin is
  // deleted, disabled or demoted, and api() turns a 401 into a return to the dashboard: that is the automatic log-out. A shift press goes to /control/panel/staff, which accepts only the admin's own
  // start or finish. The server decides what an admin may do; hiding things here is a convenience, never the lock. ----
  var adminView = null;
  function adminAct(action) {
    var go = document.getElementById("myshift-go");
    go.disabled = true;
    staffSay("Working ...", false);
    api("/control/panel/staff", {method: "POST", body: JSON.stringify({action: action})}).then(function (result) {
      if (result.data && result.data.ok) { staffSay("Done.", false); renderAdmin(result.data); }
      else { staffSay((result.data && result.data.error) || "That did not work.", true); go.disabled = false; }
    }).catch(function () { staffSay("The server could not be reached.", true); go.disabled = false; });
  }
  function renderAdminShift(me) {
    var go = document.getElementById("myshift-go");
    document.getElementById("myshift-line").textContent = me.on_shift ? "You are on shift since " + staffTime(me.since) + (me.long ? " (over 48 hours: finish it if it is over)." : ".") : "You are not on shift.";
    document.getElementById("myshift-word").textContent = me.on_shift ? "FINISH MY SHIFT" : "START MY SHIFT";
    go.className = "mx-btn ctl-btn mx-" + (me.on_shift ? "active" : "inactive");
    go.setAttribute("aria-pressed", me.on_shift ? "true" : "false");
    go.disabled = false;
    go.onclick = function () { adminAct(me.on_shift ? "finish_shift" : "start_shift"); };
  }
  function renderAdminRoster(view) {
    var box = document.getElementById("roster");
    box.textContent = "";
    if (!view.roster.length) { box.appendChild(el("p", "Nobody is on shift.")); return; }
    view.roster.forEach(function (item) {
      var chip = el("span", item.display, "chip");
      chip.appendChild(el("small", staffTime(item.since)));
      if (item.long) { chip.appendChild(el("small", "over 48 hours", "tag")); }
      box.appendChild(chip);
    });
  }
  function renderAdminFailures(view) {
    var list = document.getElementById("failures");
    list.textContent = "";
    if (!view.failures.length) { list.appendChild(el("p", "No open failures.")); return; }
    view.failures.forEach(function (failure) {
      var box = el("div", undefined, "item");
      box.appendChild(el("p", failure.display + ": " + failure.cause + (failure.latest_cause !== failure.cause ? " (latest: " + failure.latest_cause + ")" : ""), "strong"));
      box.appendChild(el("p", "Red at " + staffTime(failure.first_at) + ", " + failure.alarms + (failure.alarms === 1 ? " alarm" : " alarms") + (failure.alarms > 1 ? ", the last at " + staffTime(failure.last_at) : "") + "."));
      box.appendChild(el("p", failure.people.length ? "With " + failure.people.join(", ") + "." : "Nobody has it yet."));
      var seen = failure.seen || [];
      box.appendChild(el("p", seen.length ? "On it: " + seen.map(function (item) { return staffSeen(item); }).join("; ") + "." : "Nobody has said they are on it yet."));
      list.appendChild(box);
    });
  }
  function renderAdminDone(view) {
    renderFinished(document.getElementById("done"), view.done, staffTime, function (by) { return by === "super" ? "the super user" : by; });
  }
  function renderAdmin(view) {
    adminView = view;
    renderAdminShift(view.me);
    document.getElementById("sum-roster").textContent = rosterSummary(view.roster.map(function (item) { return item.display; }));
    document.getElementById("sum-failures").textContent = failuresSummary(view.failures.length);
    document.getElementById("sum-done").textContent = doneSummary(view.done.length);
    var wanted = urgentOpen(urgentSeen, view.failures.length);
    if (wanted !== null) { document.getElementById("sec-failures").open = wanted; }
    urgentSeen = view.failures.length;
    renderAdminRoster(view);
    renderAdminFailures(view);
    renderAdminDone(view);
    if (view.matrix) { mxShow(!!view.matrix.available); }
  }
  function loadAdmin() { api("/control/panel/me", {method: "GET"}).then(function (result) { if (result.data && result.data.ok) { renderAdmin(result.data); } }).catch(function () {}); }
  document.getElementById("out").addEventListener("click", function () { fetch("/staff/logout", {method: "POST", credentials: "same-origin"}).then(function () { location.href = "/control/login"; }); });
//@@END
__MATRIX_SCRIPT__
__ENCODERS_SCRIPT__
//@@SUPER
  load();
  setInterval(load, 4000);
  loadMaintenance();
  setInterval(loadMaintenance, 30000);          // it changes only when he presses something (the answer to a press redraws it), so 30 s is plenty and leaves the request budget to the live cards
//@@END
//@@ADMIN
  loadAdmin();
  setInterval(loadAdmin, 4000);
//@@END
  loadReports();
  setInterval(loadReports, 30000);
</script>
</body>
</html>
"""


def page_style() -> str:
    """The look the sign-in page, the control panel and the Staff page share."""
    return _PAGE_STYLE + glass.PAGE_STYLE


_STAFF_WAY_ADDRESS = re.compile(r"https://[A-Za-z0-9][A-Za-z0-9.-]*(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?")


def login_page_password(staff_url=None, dashboard_url=None) -> str:
    """Where the super user and staff sign in with a name and a password (the page shown once a password is set up). Self-contained: no outside resource, no form, nothing stored in the
    browser. `staff_url` is the office PCs' staff address, handed in by the server that makes the page (the template itself names no address); it becomes one plain link, and only when it is a
    plain https address, so nothing an attacker could shape ever lands in the page. `dashboard_url` is the same kind of hand-in for the "Back to the dashboard" button (see _back_link)."""
    if _plain_https(staff_url):
        way = f'<p class="hint">Staff: sign in at <a href="{staff_url}">the staff address</a>, from an office PC.</p>'
    else:
        way = ""
    return (_LOGIN_PASSWORD_HTML.replace("__STYLE__", _PAGE_STYLE).replace("__BACK_STYLE__", _BACK_STYLE + glass.LOGIN_STYLE)
            .replace("__BACK__", _back_link(dashboard_url)).replace("__STAFF_WAY__", way))


IDLE_STYLE = """
  .idle-warning { position:fixed; left:12px; right:12px; bottom:12px; z-index:60; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px 16px; padding:14px 16px;
                  border:1px solid #f5a524; border-radius:14px; background:#1a1405; color:#f4e7c7; box-shadow:0 12px 40px rgba(0,0,0,.6); }
  .idle-warning[hidden] { display:none; }
  .idle-warning p { margin:0; flex:1 1 16rem; }
  .idle-warning b { font-variant-numeric:tabular-nums; }
  .idle-warning button { min-height:48px; min-width:11rem; padding:10px 22px; border:0; border-radius:12px; background:#f5a524; color:#1a1405; font:700 1rem system-ui, sans-serif; cursor:pointer; }
  .idle-warning button:focus-visible { outline:3px solid #ffffff; outline-offset:3px; }
"""

IDLE_HTML = """<div id="idle-warning" class="idle-warning" role="alert" hidden>
  <p>Nothing has been touched for a while, so you will be signed out soon and taken back to the dashboard. <b id="idle-left" aria-hidden="true">30</b><span aria-hidden="true"> s</span></p>
  <button id="idle-stay" type="button">Stay signed in</button>
</div>"""

IDLE_SCRIPT = r"""  // ==== Idle log-out (begin)
  // His request (2026-11-18): the super user and an admin are signed out after 3 minutes without a touch, and the page goes back to the dashboard. The server enforces it too: the session cookie
  // itself lasts only 3 minutes and is renewed here only when a person really touches the page (pointer, key, touch, wheel: never the page's own refresh, never a mouse that was merely bumped).
  // The last touch is shared between tabs through localStorage (where the browser allows it), so a second tab that is being used keeps the first one signed in too. The last 30 seconds show a
  // message with a Stay signed in button; any touch also stays signed in. Ending only empties THIS browser's cookies (the real log-out ends every session, which an idle tab must not do).
  var IDLE_LIMIT_MS = 180000, IDLE_WARN_MS = 30000, IDLE_RENEW_GAP_MS = 10000, IDLE_STORE = "wd_last_touch";
  var HOME_URL = "__HOME__";
  var idleMine = Date.now(), idleLastRenew = Date.now(), idleLastKept = 0, idleEnding = false, idleShown = false;
  function idleLeft(now, mine, stored) { return IDLE_LIMIT_MS - (now - Math.max(mine, stored)); }
  function idlePhase(left) { if (left <= 0) { return "end"; } return left <= IDLE_WARN_MS ? "warn" : "calm"; }
  function idleShouldRenew(now, last) { return now - last >= IDLE_RENEW_GAP_MS; }
  function idleSeconds(left) { return left <= 0 ? 0 : Math.ceil(left / 1000); }
  function idleStored() { try { var n = parseInt(window.localStorage.getItem(IDLE_STORE), 10); return isFinite(n) ? n : 0; } catch (e) { return 0; } }
  function idleKeep(now) { if (now - idleLastKept < 1000) { return; } idleLastKept = now; try { window.localStorage.setItem(IDLE_STORE, String(now)); } catch (e) { /* storage may be blocked: this tab still counts its own touches */ } }
  function idleShow(on, seconds) {
    var box = document.getElementById("idle-warning");
    if (on && !idleShown) { idleShown = true; box.hidden = false; }                   // role=alert: announced once, when it appears
    if (!on && idleShown) { idleShown = false; box.hidden = true; }
    if (on) { document.getElementById("idle-left").textContent = String(seconds); }
  }
  function idleEnd() {
    if (idleEnding) { return; }
    idleEnding = true;
    fetch("/control/session/end", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: "{}"}).catch(function () {}).then(function () { location.replace(HOME_URL); });
  }
  function idleTouch() {
    var now = Date.now();
    idleMine = now;
    idleKeep(now);
    idleShow(false, 0);
    if (idleShouldRenew(now, idleLastRenew)) {
      idleLastRenew = now;
      fetch("/control/session/renew", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: "{}"}).then(function (reply) { if (reply.status === 401) { idleEnd(); } }).catch(function () {});
    }
  }
  function idleTick() {
    var left = idleLeft(Date.now(), idleMine, idleStored()), phase = idlePhase(left);
    if (phase === "end") { idleEnd(); } else { idleShow(phase === "warn", idleSeconds(left)); }
  }
  ["pointerdown", "keydown", "touchstart", "wheel", "input"].forEach(function (name) { window.addEventListener(name, idleTouch, {passive: true, capture: true}); });
  setInterval(idleTick, 1000);
  // ==== Idle log-out (end)"""


def panel_page(admin_name=None, home_url=None) -> str:
    """The control page: both nodes side by side, the four buttons and a log-out, and a live table of when each node last heard each studio. It holds no secret: everything it shows
    is fetched after sign-in, and a press goes to the server, which checks the session again.
    With `admin_name` (an ADMIN's display name, his request of 2026-11-16) it is the smaller page: made from the same template with every super-user-only part CUT OUT (the node and access
    buttons, the account list and its add and reset forms, the latency table, and the script that drives them), so an admin's browser never holds a button or a line of code for something
    they may not do. The server refuses those requests anyway; this is the second lock. The name is escaped, so a display name can never become markup."""
    admin = admin_name is not None
    home = home_url if _plain_https(home_url) else "/"                          # where the idle log-out leads: this node's dashboard, or on the staff door the public one (a plain https address only)
    html = (_PANEL_HTML.replace("__IDLE_STYLE__", IDLE_STYLE + glass.PAGE_STYLE + glass.LIVELY_STYLE + brand.DOG_STYLE).replace("__IDLE_HTML__", IDLE_HTML).replace("__IDLE_SCRIPT__", IDLE_SCRIPT.replace("__HOME__", home)).replace("__STYLE__", _PAGE_STYLE).replace("__MATRIX_STYLE__", matrix_pages.CARD_STYLE).replace("__PANEL_STYLE__", _PANEL_STYLE + finished_view.STYLE + incident_view.STYLE).replace("__INCIDENT_SCRIPT__", incident_view.SCRIPT).replace("__FINISHED_SCRIPT__", finished_view.SCRIPT).replace("__MATRIX_CARD__", matrix_pages.CARD_HTML)
            .replace("__MATRIX_SCRIPT__", matrix_pages.CARD_SCRIPT).replace("__ENCODERS_STYLE__", encoder_pages.CARD_STYLE)
            .replace("__ENCODERS_CARD__", encoder_pages.CARD_HTML).replace("__ENCODERS_SCRIPT__", encoder_pages.CARD_SCRIPT))
    drop, keep = ("SUPER", "ADMIN") if admin else ("ADMIN", "SUPER")
    html = re.sub(rf"<!--{drop}-->.*?<!--/{drop}-->\n?", "", html, flags=re.S)
    html = re.sub(rf"//@@{drop}\n.*?//@@END\n", "", html, flags=re.S)
    html = re.sub(rf"<!--/?{keep}-->\n?", "", html)
    html = re.sub(rf"//@@(?:{keep}|END)\n", "", html)
    who = f"Signed in as {_html.escape(str(admin_name), quote=True)} (admin)" if admin else "Signed in as the super user"
    return html.replace("__WHO__", who).replace("__DOG__", brand.dog_svg("dog-logo", "bar"))
