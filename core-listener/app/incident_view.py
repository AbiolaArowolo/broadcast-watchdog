# File:         incident_view.py
# Purpose:      The "Every incident" list of the control page's Incident reports, redrawn (his request, 2026-11-22: "every incident should be properly categorized for easy and proper understanding,
#               too long"). The old list was one ten-column table with a folded detail row under every incident. Now each incident is put in a CATEGORY by what went red (player down, machine not
#               reporting, frozen or paused picture, black picture, silence, dead air or off air, nothing playing, the Zixi or Site C feed, other). A bar chart says how many of each, each
#               category is a fold that opens by itself only when it holds an open incident, and each incident is a short card with its details folded.
# Inputs:       Nothing at import time: two strings the control page pastes into its own style and script. At run time the script is given the list of reports the server already sends.
# Outputs:      STYLE (CSS) and SCRIPT (JavaScript defining repCategoryOf, repGroup and renderIncidentGroups).
# Dependencies: Python standard library only. The script uses functions the page's reports code already has (el, repClock, repFacts, repLengthText, repFoundText, repBarPct, mxCountWord, the
#               repOpen map and the .bar-row, .rep-word and .rep-facts styles).
"""Why it is shaped like this (plain words).

A person opening the reports wants to know "what keeps going wrong" before "what happened at 8:21 on Sunday". Grouping by the thing that went red answers the first question at a glance (the bars),
and the folds keep the second one a tap away. Nothing about an incident is dropped: every fact the old detail row showed (the clip, who was on shift, who was on it, what they did, what they wrote)
is still there, under the card's Details toggle, built by the same repFacts function as before.

The category is decided on the page from the words the server already sends (the cause that went red, and the studio key for the Zixi and Site C streams), by one ordered table: the first rule that
matches wins, and anything unknown lands in "Other" instead of being lost. Everything is written with textContent, never as markup.
"""

STYLE = """
  /* Incident categories (incident_view.py) */
  .rep-cat { border:1px solid var(--line); border-radius:12px; margin:0 0 10px; background:rgba(255,255,255,.02); }
  .rep-cat > summary { list-style:none; cursor:pointer; display:flex; flex-wrap:wrap; align-items:center; gap:4px 12px; padding:10px 14px; min-height:44px; }
  .rep-cat > summary::-webkit-details-marker { display:none; }
  .rep-cat > summary::before { content:""; flex:none; width:7px; height:7px; border-right:2px solid var(--muted); border-bottom:2px solid var(--muted); transform:rotate(-45deg); transition:transform .15s; }
  .rep-cat[open] > summary::before { transform:rotate(45deg); }
  .rep-cat > summary:focus-visible { outline:3px solid var(--accent); outline-offset:-3px; border-radius:12px; }
  .rep-cat-name { font-weight:700; color:var(--text); }
  .rep-cat-count { color:var(--muted); font-size:.86rem; }
  .rep-items { list-style:none; margin:0; padding:0 12px 12px; display:grid; gap:8px; }
  .rep-item { padding:10px 12px; border:1px solid var(--line); border-radius:10px; background:rgba(255,255,255,.02); }
  .rep-item-head { display:flex; flex-wrap:wrap; align-items:center; gap:4px 10px; }
  .rep-item-name { color:var(--text); }
  .rep-item-time { color:var(--muted); font-size:.82rem; }
  .rep-item-line { margin:4px 0 0; color:var(--text); font-size:.9rem; line-height:1.4; overflow-wrap:anywhere; }
  .rep-item-line.dim { color:var(--muted); }
  details.rep-more { margin-top:6px; }
  details.rep-more > summary { cursor:pointer; color:var(--accent); font-size:.86rem; min-height:24px; padding:2px 0; }
  details.rep-more > summary:focus-visible { outline:3px solid var(--accent); outline-offset:2px; }
  /* On a phone each category is two lines (its name and count, then the bar) instead of three */
  @media (max-width:640px) {
    #rep-cats .bar-row { grid-template-columns:1fr auto; gap:4px 12px; }
    #rep-cats .bar-name { grid-column:1; grid-row:1; }
    #rep-cats .bar-val { grid-column:2; grid-row:1; display:flex; align-items:baseline; gap:8px; }
    #rep-cats .bar-val small { display:inline; }
    #rep-cats .bar-track { grid-column:1 / -1; grid-row:2; }
  }
"""

SCRIPT = """
  // ---- Incident categories (incident_view.py). The first rule that matches wins; anything else is "Other". ----
  var REP_CATEGORIES = [
    {label: "Zixi or Site C feed", test: function (report) { return /^SITE_C/i.test(report.endpoint || "") || /zixi|site_c/i.test(report.playout || ""); }},
    {label: "Machine not reporting", test: function (report) { return /heartbeat|telemetry|never reported|waiting/i.test(report.cause || ""); }},
    {label: "Player down", test: function (report) { return /player|launcher|engine|process|not running/i.test(report.cause || ""); }},
    {label: "Frozen or paused picture", test: function (report) { return /frozen|freez|paused|motion/i.test(report.cause || ""); }},
    {label: "Black picture", test: function (report) { return /black/i.test(report.cause || ""); }},
    {label: "Silence", test: function (report) { return /silen|audio/i.test(report.cause || ""); }},
    {label: "Dead air or off air", test: function (report) { return /dead.?air|off.?air/i.test(report.cause || ""); }},
    {label: "Nothing playing", test: function (report) { return /no item|nothing|idle|empty/i.test(report.cause || ""); }}
  ];
  function repCategoryOf(report) {
    for (var index = 0; index < REP_CATEGORIES.length; index += 1) {
      if (REP_CATEGORIES[index].test(report)) { return REP_CATEGORIES[index].label; }
    }
    return "Other";
  }
  // The incidents grouped by category: biggest group first (then by name), each with how many are open and how many are done. Pure: it touches nothing on the page.
  function repGroup(reports) {
    var groups = {}, order = [];
    reports.forEach(function (report) {
      var label = repCategoryOf(report);
      if (!groups[label]) { groups[label] = {label: label, items: [], open: 0, done: 0}; order.push(label); }
      groups[label].items.push(report);
      if (report.done) { groups[label].done += 1; } else { groups[label].open += 1; }
    });
    return order.map(function (label) { return groups[label]; }).sort(function (a, b) { return b.items.length - a.items.length || (a.label < b.label ? -1 : 1); });
  }
  var repCatOpen = {};
  function repCountText(group) { return mxCountWord(group.items.length, "incident", "incidents"); }
  function repItem(report) {
    var item = el("li", undefined, "rep-item"), head = el("div", undefined, "rep-item-head");
    head.appendChild(el("span", report.done ? "DONE" : "OPEN", "rep-word " + (report.done ? "rep-done" : "rep-open")));
    head.appendChild(el("b", report.playout, "rep-item-name"));
    head.appendChild(el("span", repClock(report.red_at, "America/New_York") + " New York", "rep-item-time"));
    item.appendChild(head);
    item.appendChild(el("p", report.cause + (report.done && repLengthText(report) !== "-" ? " - lasted " + repLengthText(report) : ""), "rep-item-line"));
    if (report.done) { item.appendChild(el("p", "Finished by " + report.done.by + (repFoundText(report) !== "-" ? ". Cause found: " + repFoundText(report) : "."), "rep-item-line dim")); }
    var more = el("details", undefined, "rep-more"), summary = el("summary", "Details"), facts = el("dl", undefined, "rep-facts");
    more.open = repOpen[report.fid] === true;
    summary.addEventListener("click", function () { repOpen[report.fid] = !more.open; });     // the state AFTER the click, so a redraw keeps what the person chose
    repFacts(report).forEach(function (pair) { facts.appendChild(el("dt", pair[0])); facts.appendChild(el("dd", pair[1])); });
    more.appendChild(summary);
    more.appendChild(facts);
    item.appendChild(more);
    return item;
  }
  function renderIncidentGroups(reports) {
    var groups = repGroup(reports), chart = document.getElementById("rep-cats"), box = document.getElementById("rep-groups");
    var top = groups.reduce(function (most, group) { return Math.max(most, group.items.length); }, 0);
    chart.textContent = "";
    box.textContent = "";
    groups.forEach(function (group) {
      var row = el("div", undefined, "bar-row"), track = el("div", undefined, "bar-track"), fill = el("div", undefined, "bar-fill"), value = el("div", String(group.items.length), "bar-val");
      fill.style.width = repBarPct(group.items.length, top) + "%";
      track.appendChild(fill);
      track.setAttribute("role", "img");
      track.setAttribute("aria-label", group.label + ": " + repCountText(group) + (group.open ? ", " + group.open + " open" : ", all done"));
      value.appendChild(el("small", group.open ? group.open + " open" : "all done"));
      row.appendChild(el("div", group.label, "bar-name"));
      row.appendChild(track);
      row.appendChild(value);
      chart.appendChild(row);
      // A category opens by itself only when it holds an open incident, and then keeps whatever the person did to it.
      var fold = el("details", undefined, "rep-cat"), summary = el("summary"), list = el("ul", undefined, "rep-items");
      fold.open = repCatOpen[group.label] === undefined ? group.open > 0 : repCatOpen[group.label];
      summary.addEventListener("click", function () { repCatOpen[group.label] = !fold.open; });
      summary.appendChild(el("span", group.label, "rep-cat-name"));
      summary.appendChild(el("span", repCountText(group), "rep-cat-count"));
      if (group.open) { summary.appendChild(el("span", group.open + " OPEN", "rep-word rep-open")); }
      fold.appendChild(summary);
      group.items.forEach(function (report) { list.appendChild(repItem(report)); });
      fold.appendChild(list);
      box.appendChild(fold);
    });
  }
"""
