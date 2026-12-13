# File:         finished_view.py
# Purpose:      The look and the script of the "Finished in the last 24 hours" list, shared by the super user's control page, the admin's control page and the staff page, so all three show a
#               finished failure the same way (his request, 2026-11-22: the list was "too much notes", he asked for something visual). One card per failure: a green tick, the playout and when it
#               was finished, who finished it, the two short answers (Cause and Action) as chips, and the free-text note folded behind a "Note" toggle instead of printed in a sentence.
# Inputs:       Nothing at import time: two strings the pages paste into their own style and script. At run time the script is given the list from the server, a time formatter and a name formatter.
# Outputs:      STYLE (CSS) and SCRIPT (JavaScript defining renderFinished).
# Dependencies: Python standard library only. The script needs the page's own el(tag, text, className) helper; the style needs the page's --line, --muted, --text, --accent and --good colours.
"""Why it is shaped like this (plain words).

The old list wrote every finished failure as one long sentence: "MAIN-USA, finished Sun 08:10 AM by Ada: Cause: ... Action: ... what she typed". Three facts and a free note ran together, and the
note could be as long as the person liked. Here the two chosen answers are short labels, so they become chips; the note is the only free text, so it is folded away until someone wants it.

Everything is written with textContent or text nodes, never as markup, so a note or a name that looks like markup is shown as plain text. The tick is drawn with CSS borders (no picture, no
special character), hidden from screen readers, and the card is a list item inside a real list.
"""

STYLE = """
  /* Finished list (finished_view.py): one card per failure */
  .fin-list { list-style:none; margin:0; padding:0; display:grid; gap:10px; }
  .fin-card { position:relative; padding:12px 14px 12px 54px; border:1px solid var(--line); border-radius:12px; background:rgba(255,255,255,.025); }
  .fin-tick { position:absolute; left:14px; top:13px; width:26px; height:26px; border-radius:50%; border:2px solid var(--good); background:rgba(61,220,151,.12); }
  .fin-tick::after { content:""; position:absolute; left:7px; top:2px; width:6px; height:12px; border:solid var(--good); border-width:0 2px 2px 0; transform:rotate(45deg); }
  .fin-head { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:baseline; gap:2px 12px; }
  .fin-name { font-size:1rem; color:var(--text); }
  .fin-time { color:var(--muted); font-size:.82rem; white-space:nowrap; }
  .fin-by { margin:2px 0 0; color:var(--muted); font-size:.84rem; }
  .fin-chips { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
  .fin-chip { display:inline-flex; flex-wrap:nowrap; gap:8px; align-items:baseline; max-width:100%; padding:4px 11px; border:1px solid var(--line); border-radius:12px; font-size:.84rem; line-height:1.35; color:var(--text); background:rgba(255,255,255,.04); }
  .fin-chip small { flex:none; color:var(--muted); font-size:.66rem; letter-spacing:.08em; text-transform:uppercase; font-weight:700; }
  .fin-chip > span { min-width:0; overflow-wrap:anywhere; }
  .fin-chip.none { color:var(--muted); }
  details.fin-note { margin-top:8px; }
  details.fin-note > summary { cursor:pointer; color:var(--accent); font-size:.86rem; min-height:24px; padding:2px 0; }
  details.fin-note > summary:focus-visible { outline:3px solid var(--accent); outline-offset:2px; }
  details.fin-note > p { margin:6px 0 0; padding:8px 12px; border-left:3px solid var(--line); color:var(--text); font-size:.9rem; line-height:1.45; white-space:pre-wrap; overflow-wrap:anywhere; }
"""

SCRIPT = """
  // ---- The finished list (finished_view.py). Text only. `timeText(iso)` and `byText(name)` are the page's own formatters. ----
  function finChip(label, value, extra) {
    var chip = el("span", undefined, "fin-chip" + (extra ? " " + extra : ""));
    if (label) { chip.appendChild(el("small", label)); }
    chip.appendChild(el("span", value));
    return chip;
  }
  // The page refreshes this list every few seconds. A note someone is reading must not fold itself shut when that happens, so the open notes are remembered by failure, and a refresh that
  // brings nothing new draws nothing at all.
  var finOpen = {};
  function renderFinished(box, items, timeText, byText) {
    var signature = JSON.stringify(items);
    if (box._finSignature === signature) { return; }
    box._finSignature = signature;
    box.textContent = "";
    if (!items.length) { box.appendChild(el("p", "Nothing finished in the last day.", "hint")); return; }
    var list = el("ul", undefined, "fin-list");
    items.forEach(function (item) {
      var card = el("li", undefined, "fin-card");
      var tick = el("span", undefined, "fin-tick");
      tick.setAttribute("aria-hidden", "true");
      card.appendChild(tick);
      var head = el("div", undefined, "fin-head");
      head.appendChild(el("b", item.display, "fin-name"));
      head.appendChild(el("span", timeText(item.done_at), "fin-time"));
      card.appendChild(head);
      card.appendChild(el("p", "Finished by " + byText(item.done_by), "fin-by"));
      var chips = el("div", undefined, "fin-chips");
      if (item.cause) { chips.appendChild(finChip("Cause", item.cause)); }
      if (item.fix) { chips.appendChild(finChip("Action", item.fix)); }
      if (!item.cause && !item.fix) { chips.appendChild(finChip("", "No cause or action recorded", "none")); }
      card.appendChild(chips);
      if (item.note) {
        var note = el("details", undefined, "fin-note");
        note.appendChild(el("summary", "Note"));
        note.appendChild(el("p", item.note));
        note.open = finOpen[item.fid] === true;
        note.addEventListener("toggle", function () { finOpen[item.fid] = note.open === true; });
        card.appendChild(note);
      }
      list.appendChild(card);
    });
    box.appendChild(list);
  }
"""
