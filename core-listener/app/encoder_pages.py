# File:         encoder_pages.py
# Purpose:      The ENCODERS section of the control panel, as plain text: CARD_STYLE, CARD_HTML and CARD_SCRIPT (a table of the four stream encoders with their live state, a Restart button for
#               each, an ask-first step with a plain warning, the result of the press and when each was last restarted from here). Handed to control_access.panel_page(), which places it
#               directly under the AV matrix card.
# Inputs:       Nothing at run time here: these are text constants. The script asks /control/panel/encoders itself; the server answers it ONLY for the signed-in super user, and 404 for
#               everyone else (and on a Core with no encoder login), in which case the section stays hidden and says nothing.
# Outputs:      The three constants (no secret, no login, no outside resource). The encoders' addresses come from the server's answer, which only the super user can read.
# Dependencies: None. The script uses the panel script's own helpers (api, el, repTimes) and the matrix card's styles (mx-table, mx-wrap, mx-refresh, mx-stamp).
CARD_STYLE = """
  .enc-bar { display:flex; align-items:center; justify-content:flex-end; gap:12px; margin:0 0 10px; }
  table.enc-table { min-width:36rem; }
  table.enc-table tbody th { width:auto; white-space:normal; }
  table.enc-table tbody th small { display:block; color:var(--muted); font-weight:400; margin-top:2px; }
  .enc-state { display:inline-flex; align-items:center; gap:8px; font-weight:600; white-space:nowrap; }
  .enc-dot { width:10px; height:10px; border-radius:50%; background:#6c7a93; flex:none; }
  .enc-up .enc-dot { background:#3ecf8e; }
  .enc-down .enc-dot { background:#ff9a2e; }
  .enc-up { color:#7fe3b4; }
  .enc-down { color:#ffbe73; }
  button.enc-btn { min-height:44px; padding:8px 18px; border-radius:999px; border:1px solid #6b2a33; background:#2a1519; color:#ffb3bb; font:600 .9rem system-ui, sans-serif; cursor:pointer; white-space:nowrap; }
  button.enc-btn:hover:not(:disabled) { border-color:#ff4d5e; color:#fff; }
  button.enc-btn:disabled { opacity:.6; cursor:default; }
  button.enc-btn small { display:block; font-weight:400; font-size:.72rem; }
  table.enc-table tr.enc-confirm td { background:rgba(255,77,94,.1); border-left:3px solid #ff4d5e; }
  .enc-ask { display:flex; align-items:center; flex-wrap:wrap; gap:10px 16px; }
  .enc-ask p { margin:0; flex:1 1 18rem; color:var(--text); }
  button.enc-yes { min-height:44px; padding:8px 20px; border-radius:999px; border:2px solid #ff4d5e; background:#7a1d29; color:#fff; font:700 .95rem system-ui, sans-serif; cursor:pointer; }
  button.enc-no { min-height:44px; padding:8px 20px; border-radius:999px; border:1px solid #3a4b6b; background:#17233a; color:var(--text); font:600 .95rem system-ui, sans-serif; cursor:pointer; }
  button.enc-yes:disabled, button.enc-no:disabled { opacity:.6; cursor:wait; }
  #enc-msg { min-height:1.4em; font-weight:600; margin:10px 0 0; }
  #enc-msg.enc-ok { color:var(--good, #7fe3b4); }
  #enc-msg.enc-bad { color:#ffbe73; }
"""

CARD_HTML = """
  <details class="card fold-card" id="encoders" open hidden>
    <summary><span class="ico" data-ico="encoders"><svg viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="7.5" cy="12" r="1.2"/><path d="M11 10h6M11 14h4"/></svg></span><div><h2>Encoders</h2><span class="sub sr" id="enc-line" role="status" aria-live="polite"></span></div></summary>
    <div class="card-body">
      <div class="enc-bar"><span id="enc-stamp" class="mx-stamp"></span><button id="enc-refresh" type="button" class="mx-refresh">Refresh</button></div>
      <div class="mx-wrap"><table class="mx-table enc-table"><thead><tr><th scope="col">Encoder</th><th scope="col">Address</th><th scope="col">Status</th><th scope="col">Last restart from here</th><th scope="col"><span class="sr">Restart</span></th></tr></thead><tbody id="enc-rows"></tbody></table></div>
      <p id="enc-msg" role="status" aria-live="polite"></p>
    </div>
  </details>
"""

# The display rules (pure functions: no page, no network). Time is written by the panel's own repTimes (New York and Abuja time).
_RULES = """
  // ---- The encoders section (the unpublished design notes) ----
  var ENC_POLL_MS = 6000, ENC_ASK_MS = 12000;
  function encStatusWord(item) { return item.online ? "Online" : "No answer"; }
  function encCooldownText(seconds) {
    if (!(seconds > 0)) { return ""; }
    var whole = Math.ceil(seconds);
    return "again in " + (whole >= 60 ? Math.floor(whole / 60) + "m " + ("0" + (whole % 60)).slice(-2) + "s" : whole + "s");
  }
  // When it was last restarted from this page: the time in both zones, and plainly when the encoder never answered the request.
  function encLastText(last) { return last ? repTimes(last.at) + (last.result === "unverified" ? " (the encoder did not answer, so this was not confirmed)" : "") : "Not restarted from here"; }
  function encSummary(items) {
    var up = items.filter(function (item) { return item.online; }).length;
    return up === items.length ? "All " + items.length + " answering" : up + " of " + items.length + " answering";
  }
  function encConfirmText(item) { return "Restart " + item.name + "? " + item.warning + " You will be mailed the result."; }
"""

_REST = """
  var encData = null, encAsking = "", encWorking = false, encAskTimer = null, encSig = "";
  // What a person can see of a reading (not the time it was taken): when it has not changed, the rows are left exactly as they are, so a click is never lost to a rebuild under the cursor.
  function encSignature(data) { return JSON.stringify([data.core_reached, data.configured, data.encoders]); }
  function encStamp(data) { document.getElementById("enc-stamp").textContent = data && data.checked_at ? "Read " + repClock(data.checked_at, "America/New_York") + " New York" : ""; }
  function encSay(text, good) { var box = document.getElementById("enc-msg"); box.textContent = text; box.className = text ? (good ? "enc-ok" : "enc-bad") : ""; }
  function encCancel() { encAsking = ""; if (encAskTimer) { clearTimeout(encAskTimer); encAskTimer = null; } if (encData) { encRender(encData); } }
  function encAsk(key) {
    encSay("", true);
    encAsking = key;
    if (encAskTimer) { clearTimeout(encAskTimer); }
    encAskTimer = setTimeout(encCancel, ENC_ASK_MS);            // an ask that is left alone goes away by itself: nobody finds a restart question waiting hours later
    encRender(encData);
    var no = document.getElementById("enc-no");
    if (no) { no.focus(); }                                      // the safe answer has the focus, so a stray Enter cancels
  }
  function encSend(key) {
    encWorking = true;
    encSay("Sending the restart ...", true);
    encRender(encData);
    api("/control/panel/encoders", {method: "POST", body: JSON.stringify({encoder: key, confirm: true})}).then(function (result) {
      var data = result.data || {};
      encWorking = false; encAsking = "";
      encSay(data.message || "No answer from the server.", data.state === "done");
      if (data.status) { encData = Object.assign({core_reached: true}, data.status); }
      encRender(encData);
      encLoad(true);
    }).catch(function () { encWorking = false; encAsking = ""; encSay("The server could not be reached. The restart may or may not have been sent: check the status in a moment.", false); if (encData) { encRender(encData); } });
  }
  function encRow(item) {
    var line = el("tr"), name = el("th", item.name), state = el("td"), badge = el("span", undefined, "enc-state " + (item.online ? "enc-up" : "enc-down")), act = el("td");
    name.scope = "row";
    name.appendChild(el("small", item.carries));
    badge.appendChild(el("span", undefined, "enc-dot"));
    badge.appendChild(el("span", encStatusWord(item)));
    state.appendChild(badge);
    var button = el("button", "Restart", "enc-btn"), wait = encCooldownText(item.cooldown_s);
    button.type = "button";
    button.setAttribute("aria-label", "Restart " + item.name);
    button.disabled = encWorking || !!wait;
    if (wait) { button.appendChild(el("small", wait)); }
    button.addEventListener("click", function () { encAsk(item.key); });
    act.appendChild(button);
    line.appendChild(name);
    line.appendChild(el("td", item.ip, "mx-ip"));
    line.appendChild(state);
    line.appendChild(el("td", encLastText(item.last), item.last ? "" : "mx-dim"));
    line.appendChild(act);
    return line;
  }
  function encAskRow(item) {
    var line = el("tr", undefined, "enc-confirm"), cell = el("td"), box = el("div", undefined, "enc-ask");
    cell.colSpan = 5;
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", "Confirm the restart of " + item.name);
    box.appendChild(el("p", encConfirmText(item)));
    var yes = el("button", "Yes, restart", "enc-yes"), no = el("button", "Cancel", "enc-no");
    yes.type = "button"; no.type = "button"; no.id = "enc-no";
    yes.disabled = encWorking; no.disabled = encWorking;
    yes.addEventListener("click", function () { encSend(item.key); });
    no.addEventListener("click", encCancel);
    box.addEventListener("keydown", function (event) { if (event.key === "Escape") { encCancel(); } });
    box.appendChild(yes); box.appendChild(no);
    cell.appendChild(box); line.appendChild(cell);
    return line;
  }
  function encRender(data) {
    encData = data;
    encSig = data ? encSignature(data) : "";
    var card = document.getElementById("encoders"), body = document.getElementById("enc-rows"), line = document.getElementById("enc-line");
    card.hidden = false;
    body.textContent = "";
    var items = data && data.encoders ? data.encoders : [];
    if (!data || data.core_reached === false) {
      line.textContent = "Core was not reached, so the encoders cannot be read or restarted from here right now.";
      document.getElementById("enc-stamp").textContent = "";
      return;
    }
    line.textContent = encSummary(items);
    encStamp(data);
    items.forEach(function (item) {
      body.appendChild(encRow(item));
      if (encAsking === item.key) { body.appendChild(encAskRow(item)); }
    });
  }
  function encLoad(fresh) {
    api("/control/panel/encoders" + (fresh ? "?fresh=1" : ""), {method: "GET"}).then(function (result) {
      if (result.status === 404 || result.status === 429 || !result.data) { return; }      // not set up (or over the allowance for a moment): the section stays as it is, and says nothing
      if (result.status !== 200) { return; }
      if (encAsking && !encWorking) { encData = result.data; return; }                  // a question is open: the page is not rebuilt under it (that would take the focus off Cancel)
      if (!encWorking && result.data.core_reached !== false && encSignature(result.data) === encSig) { encData = result.data; encStamp(result.data); return; }      // nothing to see has changed
      encRender(result.data);
    }).catch(function () { return; });
  }
  document.getElementById("enc-refresh").addEventListener("click", function () { encLoad(true); });
  encLoad(false);
  setInterval(function () { encLoad(false); }, ENC_POLL_MS);
"""

CARD_SCRIPT = _RULES + _REST
