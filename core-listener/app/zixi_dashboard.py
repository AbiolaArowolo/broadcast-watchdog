# File:         zixi_dashboard.py
# Purpose:      The Zixi Feed card of the monitoring dashboard (the unpublished design notes): what is drawn inside the card from the Zixi Broadcaster's own readings. Two folds in the owner's order
#               (2026-11-18), the same as every encoder: "Device and input" (the Zixi's own figures, then its UDP inputs) and "Stream status" (the verdict, the headline figures, the hour of input
#               and output bitrate, then each output to Site C). The studio PCs' multicast tiles, which the card showed before the Zixi was read, stay as a third, closed fold: they are the alarm's fallback.
# Inputs:       The `site_c_feed` block of the live frame, whose `zixi` member is app.zixi_feed's snapshot (Core's own reading, or the standby's relayed copy).
# Outputs:      Three strings (STYLE, HTML, SCRIPT) that dashboard.py substitutes into its template. Nothing here runs on the server.
# Dependencies: dashboard.py's own helpers (vzEl, uiNoun, uiPlural) and encoder_dashboard.py's (encFold, encKbps, encSvg, encNiceTop, encKbpsShort, encFact, encFigure, encSection, encIcon,
#               encLevelIcon, encAge), because both cards are one page and one look. No outside resource, no innerHTML: everything the device says is written as text.

STYLE = r"""
/* zixi-card */
/* ---- The Zixi Feed card's own parts. Everything else (folds, figures, chips, the chart box) is the Encoders card's, so the two cards look alike. ---- */
.zx-body { display:grid; gap:12px; min-width:0; padding:12px 14px 6px; }
.zx-note { margin:0; padding:10px 14px; border:1px solid rgba(var(--feed-rgb), .4); border-radius:var(--radius-sm); background:rgba(var(--feed-rgb), .06); color:var(--text-2); font-size:.88rem; overflow-wrap:anywhere; }
.zx-legend { display:flex; flex-wrap:wrap; gap:4px 18px; margin-top:8px; color:var(--text-2); font-size:.78rem; }
.zx-key { display:inline-block; width:20px; height:0; margin-right:7px; vertical-align:middle; border-top:3px solid var(--feed-ink); }
.zx-key.zx-key-out { border-top:3px dashed var(--text); }
.zx-in-area { fill:rgba(var(--feed-rgb), .32); }
.zx-in-trace { fill:none; stroke:var(--feed-ink); stroke-width:2; stroke-linejoin:round; vector-effect:non-scaling-stroke; }
.zx-out-trace { fill:none; stroke:var(--text); stroke-width:2; stroke-dasharray:7 5; stroke-linejoin:round; vector-effect:non-scaling-stroke; }
.zx-unit { display:grid; gap:2px; min-width:0; }
.zx-over { color:var(--yellow); }
.zx-pc { margin:4px 14px 16px; }
.zx-pc > .vz-tools { padding-left:2px; }
.zx-pc > .vz-body { padding-left:0; padding-right:0; }
.zx-body + .zx-pc, .zx-pc:first-of-type { margin-top:6px; }
@media (max-width:640px) {
  .zx-body { padding:10px 10px 4px; }
  .zx-pc { margin:4px 10px 14px; }
}
/* end zixi-card */
"""

# The closed third fold. The ids and the markup of the two lines inside it are the old card's own, so its code and its tests did not have to change.
HTML = """
    <details id="vz-pc" class="enc-more zx-pc">
      <summary><span class="enc-fold-title">Multicast heard at the studio PCs</span><span id="zx-pc-line" class="enc-fold-line enc-lv-nodata">the alarm uses it only when the Zixi cannot be read</span></summary>
      <div id="vz-tools" class="vz-tools"></div>
      <div id="vz-body" class="vz-body"></div>
    </details>
"""

SCRIPT = r"""
  // ==== Zixi Feed card (begin)
  // The Zixi Feed card (the unpublished design notes). Core reads the Zixi Broadcaster every few seconds and pushes what it read in every frame (`site_c_feed.zixi`); this page only draws it. Nothing
  // here asks the device anything. Everything the device said is written as TEXT. The card reads from the top: a note about what decides the alarm, then two folds (Device and input, Stream
  // status), then the closed fold of the studio PCs' multicast readings.
  var ZX_PLOT_W = 600, ZX_PLOT_H = 132;
  var ZX_ROLE_TEXT = "Zixi Broadcaster (Raspberry Pi), the unit that sends the feed on to Site C";

  // ---- The rules. None of these touches the page, so the tests run them on their own. ----
  function zxLevelWord(level) { return level === "critical" ? "Critical" : (level === "warning" ? "Attention" : (level === "ok" ? "Healthy" : "No data")); }
  // The worst level any stream has (the level the alarm machinery judged it at), or null when no stream has one.
  function zxWorst(streams) {
    var rank = {ok: 1, warning: 2, critical: 3}, best = null;
    (streams || []).forEach(function (s) { if (s && rank[s.level] && (best === null || rank[s.level] > rank[best])) { best = s.level; } });
    return best;
  }
  function zxName(s) { return s && s.label ? s.label : "Stream"; }
  // The verdict word, its level and the reasons under it, from the whole block. The reasons are EMPTY when all is well.
  function zxVerdict(block) {
    var z = block ? block.zixi : null, reasons = [];
    if (!z) { return {word: "Not read directly", level: "nodata", reasons: [{level: "nodata", text: "The Zixi is not being read directly (no Zixi login is set up on Core), so the alarm uses the studio PCs' multicast readings"}]}; }
    if (z.via === "core-lost") { return {word: "Unknown", level: "nodata", reasons: [{level: "nodata", text: "Core, which reads the Zixi, cannot be reached from this node, so the alarm uses the studio PCs' multicast readings"}]}; }
    if (z.state === "waiting") { return {word: "Waiting", level: "nodata", reasons: [{level: "nodata", text: "Waiting for the first reading from the Zixi"}]}; }
    if (z.state === "login_refused") { return {word: "Login refused", level: "warning", reasons: [{level: "warning", text: "The Zixi turned the saved login away, so it is not being read; the alarm uses the studio PCs' multicast readings until the login is put right"}]}; }
    var worst = zxWorst(z.streams);
    if (z.state === "no_answer") { reasons.push({level: worst === "critical" ? "critical" : "warning", text: "The Zixi did not answer the last readings" + (typeof z.age_s === "number" ? "; the numbers shown are " + encAge(z.age_s).replace(" ago", " old") : "")}); }
    (z.streams || []).forEach(function (s) {
      if (s.cause) { reasons.push({level: s.level === "ok" ? "nodata" : s.level, text: zxName(s) + ": " + s.cause}); }
    });
    var level = worst || "nodata";
    if (z.state === "no_answer" && level === "ok") { level = "warning"; }
    return {word: zxLevelWord(level), level: level, reasons: reasons};
  }
  function zxUptime(seconds) {
    if (typeof seconds !== "number" || seconds < 0) { return ""; }
    var days = Math.floor(seconds / 86400), hours = Math.floor(seconds % 86400 / 3600), minutes = Math.floor(seconds % 3600 / 60);
    if (days > 0) { return uiPlural(days, "day") + " " + hours + " h"; }
    return hours > 0 ? hours + " h " + minutes + " min" : minutes + " min";
  }
  function zxCount(list, test) { return (list || []).filter(test).length; }
  function zxConnected(row) { return !!row && row.status === "Connected"; }
  // The one line on the closed "Device and input" fold: the Zixi's own load and how many inputs are connected.
  function zxDeviceLine(z) {
    var load = z.load || {}, inputs = z.inputs || [], parts = [];
    if (typeof load.cpu_pct === "number") { parts.push("CPU " + Math.round(load.cpu_pct) + "%"); }
    if (typeof load.mem_pct === "number") { parts.push("memory " + Math.round(load.mem_pct) + "%"); }
    if (inputs.length) { parts.push(zxCount(inputs, zxConnected) + " of " + inputs.length + " " + uiNoun(inputs.length, "input") + " connected"); }
    return parts.join(", ");
  }
  // The one line on the closed "Stream status" fold: the verdict word, the total input and output bitrate and how many outputs are connected.
  function zxStatusLine(z, verdict) {
    var totals = z.totals || {}, outputs = z.outputs || [], parts = [verdict.word];
    if (typeof totals.in_kbps === "number") { parts.push("in " + encKbps(totals.in_kbps)); }
    if (typeof totals.out_kbps === "number") { parts.push("out " + encKbps(totals.out_kbps)); }
    if (outputs.length) { parts.push(zxCount(outputs, zxConnected) + " of " + outputs.length + " " + uiNoun(outputs.length, "output") + " connected"); }
    return parts.join(", ");
  }
  // The four headline figures [{label, value, sub}] from what the Zixi really reports. A figure it does not report says "not reported", never a zero.
  function zxKpis(z) {
    var totals = z.totals || {}, inputs = z.inputs || [], outputs = z.outputs || [], kpis = [];
    kpis.push({label: "Input", value: typeof totals.in_kbps === "number" ? encKbps(totals.in_kbps) : "not reported", sub: inputs.length ? zxCount(inputs, zxConnected) + " of " + inputs.length + " " + uiNoun(inputs.length, "input") + " connected" : ""});
    kpis.push({label: "Output to Site C", value: typeof totals.out_kbps === "number" ? encKbps(totals.out_kbps) : "not reported", sub: outputs.length ? zxCount(outputs, zxConnected) + " of " + outputs.length + " " + uiNoun(outputs.length, "output") + " connected" : ""});
    var trips = outputs.filter(function (o) { return o.stats && typeof o.stats.rtt_ms === "number"; });
    kpis.push({label: "Round trip", value: trips.length ? Math.max.apply(null, trips.map(function (o) { return o.stats.rtt_ms; })) + " ms" : "not reported", sub: trips.map(function (o) { return o.name + " " + o.stats.rtt_ms + " ms"; }).join(", ")});
    var lost = null, recovered = null;
    outputs.forEach(function (o) {
      if (typeof o.lost_5m === "number") { lost = (lost === null ? 0 : lost) + o.lost_5m; }
      if (typeof o.recovered_5m === "number") { recovered = (recovered === null ? 0 : recovered) + o.recovered_5m; }
    });
    kpis.push({label: "Packets lost, 5 min", value: lost === null ? "counting ..." : String(lost), sub: recovered === null ? "" : uiPlural(recovered, "packet") + " recovered"});
    return kpis;
  }
  // What the Zixi says about one UDP input, as [label, value] pairs; a figure it does not report is left out, never shown as zero.
  function zxInputFacts(row) {
    var st = row.stats || {}, facts = [];
    function add(label, value, unit) { if (value !== null && value !== undefined && value !== "") { facts.push([label, unit ? value + " " + unit : String(value)]); } }
    add("Packets per second", st.packets_per_s);
    add("Jitter", st.jitter_ms, "ms");
    add("Longest gap between packets", st.gap_max_ms, "ms");
    add("Packets dropped, 5 min", typeof row.dropped_5m === "number" ? row.dropped_5m : (st.dropped === undefined ? null : "counting ..."));
    add("Out of order", st.out_of_order);
    add("Duplicates", st.duplicates);
    add("Packet loss", st.loss_pct, "%");
    facts.push(["Stream alerts", (row.alerts || []).length ? row.alerts.join(", ") : "None"]);
    if (st.tr101_ok === true || st.tr101_ok === false) { facts.push(["Transport stream check", st.tr101_ok ? "Passing" : "Errors found"]); }
    add("Up for", zxUptime(row.up_s));
    if (typeof row.connections === "number" && typeof row.disconnections === "number") { facts.push(["Since the Zixi started", uiPlural(row.connections, "connection") + ", " + uiPlural(row.disconnections, "disconnection")]); }
    return facts;
  }
  // The same for one output to Site C.
  function zxOutputFacts(row) {
    var st = row.stats || {}, facts = [];
    function add(label, value, unit) { if (value !== null && value !== undefined && value !== "") { facts.push([label, unit ? value + " " + unit : String(value)]); } }
    add("Round trip", st.rtt_ms, "ms");
    add("Jitter", st.jitter_ms, "ms");
    add("Packet loss", st.loss_pct, "%");
    add("Packets lost, 5 min", typeof row.lost_5m === "number" ? row.lost_5m : (st.arq_lost === undefined ? null : "counting ..."));
    add("Packets recovered, 5 min", typeof row.recovered_5m === "number" ? row.recovered_5m : (st.arq_recovered === undefined ? null : "counting ..."));
    add("Recovery window", row.latency_ms, "ms");
    add("Up for", zxUptime(row.up_s));
    if (typeof row.connections === "number" && typeof row.disconnections === "number") { facts.push(["Since the Zixi started", uiPlural(row.connections, "connection") + ", " + uiPlural(row.disconnections, "disconnection")]); }
    if (row.error && row.error !== "None") { facts.push(["Error", row.error]); }
    return facts;
  }
  // A chart's top rounded UP to a plain number with a little head room, in finer steps than the encoders' chart (a 10 Mbit/s feed tops out at 12, not 20, so the line is not stranded at half height).
  function zxNiceTop(value) {
    if (typeof value !== "number" || !(value > 0)) { return 1; }
    var wanted = value * 1.05, power = Math.pow(10, Math.floor(Math.log(wanted) / Math.LN10)), n = wanted / power, steps = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10], i = 0;
    while (i < steps.length - 1 && steps[i] < n - 1e-9) { i += 1; }
    return steps[i] * power;
  }
  // A line through the numbers of a series, in a box of `width` by `height`, cut where a number is missing (null): each piece starts with M. "" with fewer than two numbers.
  function zxSeries(values, width, height, top) {
    var list = values || [], n = list.length, parts = [], pen = false, numbers = 0;
    if (n < 2 || !(top > 0)) { return ""; }
    list.forEach(function (v, i) {
      if (typeof v !== "number") { pen = false; return; }
      numbers += 1;
      parts.push((pen ? "L" : "M") + (i * width / (n - 1)).toFixed(1) + "," + (height - Math.min(1, Math.max(0, v / top)) * height).toFixed(1));
      pen = true;
    });
    return numbers < 2 ? "" : parts.join(" ");
  }
  // The areas under a series, one closed shape for each unbroken run of two or more numbers.
  function zxAreas(values, width, height, top) {
    var list = values || [], n = list.length, shapes = [], run = [];
    if (n < 2 || !(top > 0)) { return shapes; }
    function close() {
      if (run.length > 1) { shapes.push("M" + run[0].x + "," + height + " L" + run.map(function (p) { return p.x + "," + p.y; }).join(" L") + " L" + run[run.length - 1].x + "," + height + " Z"); }
      run = [];
    }
    list.forEach(function (v, i) {
      if (typeof v !== "number") { close(); return; }
      run.push({x: (i * width / (n - 1)).toFixed(1), y: (height - Math.min(1, Math.max(0, v / top)) * height).toFixed(1)});
    });
    close();
    return shapes;
  }
  // How far back the history reaches in minutes, from the number of steps and the step length. The steps are anchored to the clock, so the two ends are part steps and a full hour is a step
  // or two over 60 minutes; anything from 58 to 63 minutes is said as the hour it is.
  function zxHistoryMinutes(history) {
    if (!history || !history.step_s || !history.in_kbps || history.in_kbps.length < 2) { return 0; }
    var minutes = history.in_kbps.length * history.step_s / 60;
    return minutes >= 58 && minutes <= 63 ? 60 : Math.round(minutes);
  }

  // ---- Drawing. ----
  function zxHealth(parent, verdict, z) {
    var box = vzEl("div", "enc-health enc-lv-" + verdict.level), badge = vzEl("span", "enc-badge");
    badge.appendChild(encIcon(encLevelIcon(verdict.level)));
    box.appendChild(badge);
    box.appendChild(vzEl("span", "enc-health-word", verdict.word));
    box.appendChild(vzEl("span", "enc-health-meta", z && z.via === "core" ? "Read by Core" : (z && z.load && z.load.up_s ? "Up " + zxUptime(z.load.up_s) : "")));
    box.appendChild(vzEl("p", "enc-health-role", ZX_ROLE_TEXT));
    if (verdict.reasons.length) {
      var list = vzEl("ul", "enc-reasons");
      verdict.reasons.forEach(function (r) { list.appendChild(vzEl("li", "enc-lv-" + r.level, r.text)); });
      box.appendChild(list);
    }
    parent.appendChild(box);
  }
  function zxFactsList(pairs) {
    var list = vzEl("dl", "enc-facts");
    pairs.forEach(function (pair) { encFact(list, pair[0], pair[1]); });
    return list;
  }
  function zxDevice(body, z) {
    var load = z.load || {}, hw = z.hardware || {}, net = z.network || {}, udp = z.udp || {}, section = encSection(body, "Device"), chips = vzEl("div", "enc-chips");
    function over(value, limit) { return typeof value === "number" && typeof limit === "number" && value >= limit; }
    if (typeof load.cpu_pct === "number") { encFigure(chips, "CPU", load.cpu_pct + "%", over(load.cpu_pct, load.cpu_limit) ? "over its limit of " + load.cpu_limit + "%" : (typeof load.cpu_limit === "number" ? "limit " + load.cpu_limit + "%" : "")); }
    if (typeof load.mem_pct === "number") { encFigure(chips, "Memory", load.mem_pct + "% used", over(load.mem_pct, load.mem_limit) ? "over its limit of " + load.mem_limit + "%" : (typeof hw.ram_gb === "number" ? "of " + hw.ram_gb + " GB" : "")); }
    if (typeof load.disk_used_pct === "number") { encFigure(chips, "Disk", load.disk_used_pct + "% used", typeof load.disk_free_gb === "number" ? load.disk_free_gb + " GB free" : ""); }
    if (typeof load.up_s === "number") { encFigure(chips, "Uptime", zxUptime(load.up_s), ""); }
    if (typeof net.speed_mbit === "number") { encFigure(chips, "Network link", net.speed_mbit + " Mbit/s", net.full_duplex === true ? "full duplex" : (net.full_duplex === false ? "half duplex" : "")); }
    if (typeof udp.rcvbuf_errors === "number") {
      encFigure(chips, "UDP receive errors", String(udp.rcvbuf_errors), typeof udp.rcvbuf_errors_5m === "number" ? "+" + udp.rcvbuf_errors_5m + " in 5 min" : "counting ...");
    }
    section.appendChild(chips);
    var facts = [["Hardware", hw.model], ["Processor", hw.cpu ? hw.cpu + (typeof hw.cores === "number" ? ", " + uiPlural(hw.cores, "core") : "") : null], ["Operating system", hw.os]].filter(function (pair) { return pair[1]; });
    if (facts.length) { section.appendChild(zxFactsList(facts)); }
  }
  // The address a stream is shown under comes as DATA from the Site C block (written there with its scheme in front), never from this page's own text; the Zixi's own `source` is the fallback.
  function zxAddress(s, addresses, row) {
    if (!row) { return "not found on the Zixi"; }
    return addresses[s.stream] || row.source || "";
  }
  function zxInputs(body, z, addresses) {
    var section = encSection(body, "Inputs"), list = vzEl("div", "enc-streams"), any = false;
    (z.streams || []).forEach(function (s) {
      var row = typeof s.input_index === "number" ? (z.inputs || [])[s.input_index] : null, item = vzEl("div", "enc-stream"), head = vzEl("div", "enc-stream-head");
      any = true;
      head.appendChild(vzEl("b", "", zxName(s)));
      head.appendChild(vzEl("span", "", zxAddress(s, addresses, row)));
      item.appendChild(head);
      if (row) {
        var top = vzEl("div", "enc-out-row");
        top.appendChild(vzEl("span", "", row.type ? row.type + " input" : "Input"));
        top.appendChild(vzEl("span", "enc-where", row.error && row.error !== "None" ? row.error : ""));
        top.appendChild(vzEl("span", "enc-chip enc-st-" + (zxConnected(row) && s.input === "ok" ? "connected" : "not_connected"), (row.status || "unknown") + (s.input === "no_signal" ? ", no signal" : "")));
        top.appendChild(vzEl("span", "enc-rate", typeof row.kbps === "number" ? encKbps(row.kbps) : ""));
        item.appendChild(top);
        var bar = encBar(row.kbps, row.max_kbps);
        if (bar) { item.appendChild(bar); }
        if (typeof row.max_kbps === "number" && row.max_kbps > 0) { item.appendChild(vzEl("div", "enc-note", "Largest allowed " + encKbps(row.max_kbps))); }
        item.appendChild(zxFactsList(zxInputFacts(row)));
      } else {
        item.appendChild(vzEl("div", "enc-note", "The Zixi has no input for this stream"));
      }
      list.appendChild(item);
    });
    if (any) { section.appendChild(list); }
  }
  function zxChart(body, z) {
    var h = z.history;
    if (!h || !h.in_kbps || !h.in_kbps.length) { return; }
    var all = (h.in_kbps || []).concat(h.out_kbps || []).filter(function (v) { return typeof v === "number"; });
    if (!all.length) { return; }
    var top = zxNiceTop(Math.max.apply(null, all)), box = vzEl("div", "enc-chart"), plot = vzEl("div", "enc-plot"), minutes = zxHistoryMinutes(h);
    box.appendChild(vzEl("h4", "enc-chart-title", "Input and output bitrate, last " + (minutes ? uiPlural(minutes, "minute") : "hour") + " (the lowest reading in each " + h.step_s + " seconds, so a dip stays visible)"));
    var svg = encSvg("svg", {viewBox: "0 0 " + ZX_PLOT_W + " " + ZX_PLOT_H, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false"});
    zxAreas(h.in_kbps, ZX_PLOT_W, ZX_PLOT_H, top).forEach(function (d) { svg.appendChild(encSvg("path", {"class": "zx-in-area", d: d})); });
    var inLine = zxSeries(h.in_kbps, ZX_PLOT_W, ZX_PLOT_H, top), outLine = zxSeries(h.out_kbps, ZX_PLOT_W, ZX_PLOT_H, top);
    if (inLine) { svg.appendChild(encSvg("path", {"class": "zx-in-trace", d: inLine})); }
    if (outLine) { svg.appendChild(encSvg("path", {"class": "zx-out-trace", d: outLine})); }
    plot.appendChild(svg);
    var topLine = vzEl("div", "enc-grid"), midLine = vzEl("div", "enc-grid");
    topLine.setAttribute("style", "top:0");
    topLine.appendChild(vzEl("span", "", encKbpsShort(top)));
    midLine.setAttribute("style", "top:50%");
    midLine.appendChild(vzEl("span", "", encKbpsShort(top / 2)));
    plot.appendChild(topLine);
    plot.appendChild(midLine);
    var newestIn = h.in_kbps.filter(function (v) { return typeof v === "number"; }).slice(-1)[0], newestOut = (h.out_kbps || []).filter(function (v) { return typeof v === "number"; }).slice(-1)[0];
    plot.setAttribute("role", "img");
    plot.setAttribute("aria-label", "Input and output bitrate over the last " + (minutes ? uiPlural(minutes, "minute") : "hour") + ": input now " + encKbps(newestIn) + ", output now " + encKbps(newestOut) + ", lowest input " + encKbps(Math.min.apply(null, h.in_kbps.filter(function (v) { return typeof v === "number"; }))) + ".");
    box.appendChild(plot);
    var axis = vzEl("div", "enc-axis");
    axis.appendChild(vzEl("span", "", minutes ? minutes + " min ago" : ""));
    axis.appendChild(vzEl("span", "", "Now"));
    box.appendChild(axis);
    var legend = vzEl("div", "zx-legend"), a = vzEl("span", "zx-legend-item"), b = vzEl("span", "zx-legend-item");
    a.appendChild(vzEl("i", "zx-key", ""));
    a.appendChild(vzEl("span", "", "Input from the encoder (UDP)"));
    b.appendChild(vzEl("i", "zx-key zx-key-out", ""));
    b.appendChild(vzEl("span", "", "Output to Site C"));
    legend.appendChild(a);
    legend.appendChild(b);
    box.appendChild(legend);
    body.appendChild(box);
  }
  function zxOutputs(body, z) {
    var section = encSection(body, "Outputs to Site C"), list = vzEl("div", "enc-streams"), any = false;
    (z.streams || []).forEach(function (s) {
      var row = typeof s.output_index === "number" ? (z.outputs || [])[s.output_index] : null, item = vzEl("div", "enc-stream"), head = vzEl("div", "enc-stream-head");
      any = true;
      head.appendChild(vzEl("b", "", row && row.name ? row.name : zxName(s)));
      head.appendChild(vzEl("span", "", zxName(s)));
      item.appendChild(head);
      if (row) {
        var top = vzEl("div", "enc-out-row");
        top.appendChild(vzEl("span", "", row.type ? row.type + " to Site C" : "Output"));
        top.appendChild(vzEl("span", "enc-where", ""));
        top.appendChild(vzEl("span", "enc-chip enc-st-" + (zxConnected(row) && s.output === "ok" ? "connected" : "not_connected"), (row.status || "unknown") + (s.output === "no_data" ? ", no data" : "")));
        top.appendChild(vzEl("span", "enc-rate", typeof row.kbps === "number" ? encKbps(row.kbps) : ""));
        item.appendChild(top);
        item.appendChild(zxFactsList(zxOutputFacts(row)));
      } else {
        item.appendChild(vzEl("div", "enc-note", "The Zixi has no output for this stream"));
      }
      list.appendChild(item);
    });
    if (any) { section.appendChild(list); }
  }
  function zxLadderNote(body, z) {
    var l = z.ladder;
    if (l && typeof l.amber_s === "number" && typeof l.red_s === "number") {
      body.appendChild(vzEl("div", "enc-small", "Any fault on a stream (no signal on its input, its output to Site C down, or the Zixi not answering) turns it amber after " + l.amber_s + " seconds and critical after " + l.red_s + " seconds."));
    }
  }
  function zxDeviceAndInput(parent, z, addresses) {
    encFold(parent, {key: "zixi"}, "dev", "Device and input", zxDeviceLine(z), "nodata", false, function (body) {
      zxDevice(body, z);
      zxInputs(body, z, addresses);
    });
  }
  function zxStreamStatus(parent, z, verdict) {
    encFold(parent, {key: "zixi"}, "stat", "Stream status", zxStatusLine(z, verdict), verdict.level, true, function (body) {
      zxHealth(body, verdict, z);
      var row = vzEl("div", "enc-kpis");
      zxKpis(z).forEach(function (k) {
        var tile = vzEl("div", "enc-kpi");
        tile.appendChild(vzEl("div", "enc-kpi-label", k.label));
        tile.appendChild(vzEl("div", "enc-kpi-value", k.value));
        if (k.sub) { tile.appendChild(vzEl("div", "enc-kpi-sub", k.sub)); }
        row.appendChild(tile);
      });
      body.appendChild(row);
      zxChart(body, z);
      zxOutputs(body, z);
      zxLadderNote(body, z);
    });
  }
  function renderZixi(block) {
    var host = document.getElementById("zx-body"), line = document.getElementById("zx-pc-line");
    if (!host) { return; }
    host.textContent = "";
    var z = block ? block.zixi : null, verdict = zxVerdict(block);
    if (line) { line.textContent = block && block.basis === "zixi" ? "the alarm uses them only when the Zixi cannot be read" : "deciding the alarm now"; }
    if (!z || z.state === "waiting" || !z.inputs) {
      host.appendChild(vzEl("p", "zx-note", verdict.reasons.length ? verdict.reasons[0].text : verdict.word));
      return;
    }
    if (z.via === "core-lost" || z.state === "login_refused") { host.appendChild(vzEl("p", "zx-note", verdict.reasons[0].text)); }
    var addresses = {};
    ((block && block.streams) || []).forEach(function (s) { if (s && s.stream && s.address) { addresses[s.stream] = s.address; } });
    zxDeviceAndInput(host, z, addresses);
    zxStreamStatus(host, z, verdict);
  }
  // ==== Zixi Feed card (end)
"""
