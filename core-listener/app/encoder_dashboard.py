# File:         encoder_dashboard.py
# Purpose:      The Encoders card of the monitoring dashboard (the unpublished design notes): its styles, its markup and its script, put into dashboard.py's page the same way the matrix
#               tiles are. The card is the Site C card's own deep orange folding card (the .vz styles), right below the routing setup tiles, with one folding row for each encoder. Each encoder
#               opens to two folds in the owner's order (2026-11-18): "Device and input" (the device's figures and facts, then its inputs) and "Stream status" (an operator's console in the
#               manner of a stream-health panel: a plain verdict with the reasons only when it is not Healthy, four headline figures, one clear time chart, then every output with its bitrate).
# Inputs:       The `encoders` block of the live frame (app.encoder_feed.Feed.snapshot()), and the `site_c_feed` block beside it (to show what the studio PCs hear of the same multicast group).
# Outputs:      Three strings (STYLE, HTML, SCRIPT) that dashboard.py substitutes into its template. Nothing here runs on the server.
# Dependencies: dashboard.py's own helpers (vzEl, uiState) and the .vz card styles. No outside resource, no innerHTML: everything an encoder says is written as text.

STYLE = r"""
/* encoders-card */
/* ---- The Encoders card (the unpublished design notes): the Site C card's own deep orange all the way through (.vz bar, orange-tinted panels, orange titles, one orange chart), on dark panels so the
   figures read clearly. Green, amber and red are kept for status only, and status is always a word as well as a colour. ---- */
.enc-headline { position:absolute; width:1px; height:1px; margin:-1px; padding:0; border:0; overflow:hidden; clip:rect(0 0 0 0); white-space:nowrap; }  /* the summary words are for screen readers only, like the Site C header's: the bar shows just the name */
.enc.enc-bad > .vz-summary::before { background:var(--red); box-shadow:0 0 0 2px var(--feed); }
.enc-body { display:grid; gap:12px; min-width:0; padding:12px 14px 16px; }
.enc-item { min-width:0; border:1px solid rgba(var(--feed-rgb), .5); border-radius:var(--radius-sm); background:linear-gradient(180deg, rgba(var(--feed-rgb), .1), rgba(var(--feed-rgb), .04)), var(--surface-2); overflow:hidden; }
.enc-item.enc-warning { border-color:rgba(var(--yellow-rgb),.45); }
.enc-item.enc-critical { border-color:rgba(var(--red-rgb),.6); }
.enc-row { position:relative; display:flex; align-items:center; flex-wrap:wrap; gap:6px 12px; min-height:52px; padding:10px 44px 10px 16px; cursor:pointer; list-style:none; }
.enc-row::-webkit-details-marker { display:none; }
.enc-row::after { content:""; position:absolute; right:18px; top:50%; width:9px; height:9px; margin-top:-7px; border-right:2px solid var(--feed-ink); border-bottom:2px solid var(--feed-ink); transform:rotate(45deg); }
.enc-item[open] > .enc-row::after { margin-top:-3px; transform:rotate(-135deg); }
.enc-row:focus-visible { outline:2px solid var(--feed-ink); outline-offset:-2px; }
.enc-dot { flex:none; width:11px; height:11px; border-radius:50%; background:var(--muted); }
.enc-ok .enc-dot { background:var(--green); }
.enc-warning .enc-dot { background:var(--yellow); }
.enc-critical .enc-dot { background:var(--red); }
.enc-name { min-width:0; font-weight:700; color:var(--text); overflow-wrap:anywhere; }
.enc-word { font-size:12px; font-weight:700; letter-spacing:.1em; color:var(--text-2); }
.enc-ok .enc-word { color:var(--green); }
.enc-warning .enc-word { color:var(--yellow); }
.enc-critical .enc-word { color:var(--red); }
.enc-line { flex:1 1 220px; min-width:0; color:var(--muted); font-size:12.5px; overflow-wrap:anywhere; }
.enc-detail { display:grid; gap:18px; min-width:0; padding:4px 16px 18px; border-top:1px solid rgba(var(--feed-rgb), .35); }
.enc-detail > * { min-width:0; }
/* the verdict, like a stream-health panel's first line */
.enc-health { display:flex; align-items:center; flex-wrap:wrap; gap:6px 12px; padding-top:14px; }
.enc-badge { flex:none; display:grid; place-items:center; width:34px; height:34px; border:2px solid currentColor; border-radius:50%; }
.enc-badge svg { width:18px; height:18px; display:block; }
.enc-health-word { font-size:1.3rem; font-weight:700; line-height:1.15; }
.enc-health-meta { margin-left:auto; color:var(--muted); font-size:.9rem; text-align:right; overflow-wrap:anywhere; }
.enc-health-role { flex:1 0 100%; margin:0; color:var(--muted); font-size:.85rem; }
.enc-lv-ok { color:var(--green); }
.enc-lv-warning { color:var(--yellow); }
.enc-lv-critical { color:var(--red); }
.enc-lv-nodata { color:var(--muted); }
/* four headline figures */
.enc-kpis { display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:10px; }
.enc-kpi { min-width:0; padding:12px 14px; border:1px solid rgba(var(--feed-rgb), .4); border-radius:var(--radius-sm); background:rgba(var(--feed-rgb), .08); }
.enc-kpi-label { color:var(--feed-ink); font-size:.82rem; }
.enc-kpi-value { margin-top:6px; color:var(--text); font-size:1.3rem; font-weight:700; line-height:1.15; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.enc-kpi-sub { margin-top:4px; color:var(--muted); font-size:.78rem; overflow-wrap:anywhere; }
/* the one chart: a labelled area, newest at the right */
.enc-chart { padding:14px 14px 10px; border:1px solid rgba(var(--feed-rgb), .4); border-radius:var(--radius-sm); background:rgba(var(--feed-rgb), .05); }
.enc-chart-title { margin:0 0 14px; color:var(--feed-ink); font-size:.92rem; font-weight:600; }
.enc-plot { position:relative; height:132px; margin-left:2px; }
.enc-plot svg { position:absolute; left:0; top:0; width:100%; height:100%; display:block; }
.enc-grid { position:absolute; left:0; right:0; height:0; border-top:1px solid rgba(var(--feed-rgb), .4); pointer-events:none; }
.enc-grid span { position:absolute; right:2px; top:-1.35em; color:var(--muted); font-size:.72rem; font-variant-numeric:tabular-nums; }
.enc-area { fill:rgba(var(--feed-rgb), .38); }
.enc-trace { fill:none; stroke:var(--feed-ink); stroke-width:2; stroke-linejoin:round; vector-effect:non-scaling-stroke; }
.enc-wait { position:absolute; left:0; right:0; top:50%; margin:0; transform:translateY(-50%); text-align:center; color:var(--muted); font-size:.85rem; }
.enc-axis { display:flex; justify-content:space-between; margin-top:8px; color:var(--muted); font-size:.74rem; }
/* titles; and the reasons under a verdict that is not Healthy (nothing at all is shown for a healthy encoder) */
.enc-section { min-width:0; }
.enc-title { margin:0 0 10px; color:var(--feed-ink); font-size:.95rem; font-weight:600; }
.enc-reasons { flex:1 0 100%; display:grid; gap:4px; margin:4px 0 0; padding:0; list-style:none; }
.enc-reasons li { position:relative; padding-left:16px; font-size:.88rem; overflow-wrap:anywhere; }
.enc-reasons li::before { content:""; position:absolute; left:2px; top:.5em; width:7px; height:7px; border-radius:50%; background:currentColor; }
/* outputs: one block for each stream, one tidy row for each place it goes */
.enc-streams { display:grid; gap:16px; }
.enc-stream { min-width:0; }
.enc-stream-head { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:baseline; gap:2px 12px; }
.enc-stream-head b { color:var(--text); overflow-wrap:anywhere; }
.enc-stream-head span { color:var(--muted); font-size:.85rem; overflow-wrap:anywhere; }
.enc-note { margin-top:4px; color:var(--text-2); font-size:.85rem; line-height:1.45; overflow-wrap:anywhere; }
.enc-bar { height:6px; margin:8px 0 4px; border-radius:999px; background:rgba(255,255,255,.08); overflow:hidden; }
.enc-bar i { display:block; height:100%; background:var(--feed-ink); }
.enc-out-row { display:grid; grid-template-columns:minmax(0, 0.9fr) minmax(0, 1.4fr) 8.8rem 5.6rem; align-items:center; gap:2px 12px; padding:8px 0; border-top:1px solid rgba(var(--feed-rgb), .28); font-size:.88rem; }
.enc-out-row .enc-where { color:var(--muted); overflow-wrap:anywhere; }
.enc-out-row .enc-rate { color:var(--text-2); text-align:right; font-variant-numeric:tabular-nums; }
.enc-out-row .enc-chip { justify-self:start; }
.enc-chip { display:inline-block; padding:2px 10px; border:1px solid currentColor; border-radius:999px; font-size:.68rem; font-weight:700; letter-spacing:.07em; text-transform:uppercase; white-space:nowrap; }
.enc-st-connected, .enc-st-sending, .enc-st-listening { color:var(--green); }
.enc-st-not_connected, .enc-st-silent { color:var(--yellow); }
.enc-st-ok { color:var(--green); }
.enc-st-on, .enc-st-online { color:var(--green); }
.enc-st-idle, .enc-st-off, .enc-st-offline, .enc-st-unknown { color:var(--muted); }    /* information-only units: off and idle are plain facts, never amber */
.enc-st-warning { color:var(--yellow); }
.enc-st-critical { color:var(--red); }
.enc-small { margin-top:6px; color:var(--muted); font-size:.8rem; }
/* inputs and device: one fold further in */
.enc-more { border:1px solid rgba(var(--feed-rgb), .4); border-radius:var(--radius-sm); background:rgba(var(--feed-rgb), .05); }
.enc-more > summary { display:flex; align-items:center; min-height:44px; padding:8px 14px; color:var(--feed-ink); font-weight:600; font-size:.92rem; cursor:pointer; list-style:none; }
.enc-more > summary::-webkit-details-marker { display:none; }
.enc-more > summary { flex-wrap:wrap; gap:2px 12px; padding-right:40px; position:relative; }
.enc-fold-title { font-weight:700; }
.enc-fold-line { flex:1 1 12rem; min-width:0; font-size:.82rem; font-weight:500; overflow-wrap:anywhere; }
.enc-more > summary::after { content:""; position:absolute; right:16px; top:50%; margin-top:-7px; width:8px; height:8px; border-right:2px solid var(--feed-ink); border-bottom:2px solid var(--feed-ink); transform:rotate(45deg); }
.enc-more[open] > summary::after { margin-top:-3px; transform:rotate(-135deg); }
.enc-more > summary:focus-visible { outline:2px solid var(--feed-ink); outline-offset:-2px; }
.enc-more-body { display:grid; gap:16px; padding:2px 14px 14px; }
.enc-in-row { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 2fr); gap:2px 12px; padding:7px 0; border-top:1px solid rgba(var(--feed-rgb), .28); font-size:.88rem; }
.enc-in-row b { color:var(--text); }
.enc-in-row span { color:var(--text-2); overflow-wrap:anywhere; }
.enc-chips { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:8px; }
.enc-fig { min-width:0; padding:9px 12px; border:1px solid rgba(var(--feed-rgb), .35); border-radius:var(--radius-sm); background:rgba(var(--feed-rgb), .06); }
.enc-fig-label { color:var(--feed-ink); font-size:.76rem; }
.enc-fig-value { margin-top:2px; color:var(--text); font-weight:600; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.enc-fig-sub { margin-top:2px; color:var(--muted); font-size:.74rem; overflow-wrap:anywhere; }
.enc-facts { display:grid; grid-template-columns:auto 1fr; gap:4px 14px; margin:0; font-size:.8rem; }
.enc-facts dt { color:var(--muted); }
.enc-facts dd { margin:0; text-align:right; color:var(--text); overflow-wrap:anywhere; }
@media (max-width:640px) {
  .enc-body { padding:10px 10px 14px; }
  .enc-detail { padding:4px 12px 16px; }
  .enc-kpis { grid-template-columns:repeat(2, minmax(0, 1fr)); }
  .enc-out-row { grid-template-columns:minmax(0, 1fr) auto; }
  .enc-out-row .enc-rate { text-align:left; grid-column:1 / -1; order:4; }
  .enc-out-row .enc-where { grid-column:1 / -1; order:3; }
  .enc-in-row { grid-template-columns:minmax(0, 1fr); }
  .enc-health-meta { margin-left:0; text-align:left; flex:1 0 100%; }
}
/* end encoders-card */
"""

HTML = """
  <details id="enc-panel" class="vz enc vz-nodata" hidden>
    <summary class="vz-summary"><span class="eyebrow">Encoders</span><span id="enc-headline" class="enc-headline" role="status">Waiting for the first reading</span></summary>
    <div id="enc-body" class="enc-body"></div>
  </details>
"""

SCRIPT = r"""
  // ==== Encoders card (begin)
  // The Encoders card (the unpublished design notes). Core reads the encoders every few seconds and pushes what it read in every frame (`encoders`); this page only draws it. Nothing here asks an
  // encoder anything. The two small histories behind the chart (the total bitrate, and the CPU) are kept on this page for the last five minutes only; a reload starts them again. Everything an encoder
  // said is written as TEXT. Each open encoder reads from the top: the verdict, four headline figures, one chart, the outputs, and (folded) the inputs and the device.
  var encOpen = {};
  var encHistory = {};
  var ENC_HISTORY_POINTS = 60;
  var ENC_WINDOW_MS = 300000;
  var ENC_PLOT_W = 600, ENC_PLOT_H = 132;

  // ---- The rules. None of these touches the page, so the tests run them on their own. ----
  function encKbps(kbps) {
    if (typeof kbps !== "number") { return "not reported"; }
    return kbps < 1000 ? kbps + " kbit/s" : (kbps / 1000).toFixed(2) + " Mbit/s";
  }
  // The actual bitrate as a percent of the target, for the bar; never wider than the card (130), null when either is not known.
  function encTargetPercent(actual, target) {
    if (typeof actual !== "number" || typeof target !== "number" || target <= 0) { return null; }
    return Math.min(130, Math.round(actual * 100 / target));
  }
  // The points of a line from the recent numbers. With a fixed `top` (100 for a percent) the scale is 0 to that, so a flat low line stays low. With none (a bitrate) the line is scaled to its own
  // range (at least a fifth of its value, so a wobble of a percent stays small), and a line that does not move at all sits in the middle.
  function encSparkPoints(values, width, height, top) {
    var list = (values || []).filter(function (v) { return typeof v === "number"; });
    if (list.length < 2) { return ""; }
    var most = Math.max.apply(null, list), low = Math.min.apply(null, list), least = 0, high = Math.max(top, most, 1);
    if (!top) {
      var floor = Math.max(most * 0.2, 1), pad = Math.max(0, (floor - (most - low)) / 2);     // never less than a fifth of the value: a wobble of a percent must not look like a cliff
      least = Math.max(0, low - pad);
      high = Math.max(most + pad, least + floor);
    }
    return list.map(function (v, i) { return (i * width / (list.length - 1)).toFixed(1) + "," + (height - ((v - least) / (high - least)) * height).toFixed(1); }).join(" ");
  }
  // Adds one number to a series unless this reading (seq) is the one the series already has. Keeps the last `limit` numbers, and (when the time `at` is given) nothing older than five minutes.
  // True when it was added.
  function encHistoryAdd(store, id, seq, value, limit, at) {
    var series = store[id] || (store[id] = {seq: null, values: [], times: []});
    if (series.seq === seq) { return false; }
    series.seq = seq;
    series.values.push(value);
    series.times.push(typeof at === "number" ? at : null);
    if (typeof at === "number") {
      while (series.times.length > 1 && typeof series.times[0] === "number" && at - series.times[0] > ENC_WINDOW_MS) { series.values.shift(); series.times.shift(); }
    }
    if (series.values.length > limit) { series.values.splice(0, series.values.length - limit); series.times.splice(0, series.times.length - limit); }
    return true;
  }
  // A chart's top rounded UP to a plain number (1, 2, 2.5, 5 times a power of ten), with a little head room, so the labels read like 6.00 and not 5.83.
  function encNiceTop(value) {
    if (typeof value !== "number" || !(value > 0)) { return 1; }
    var wanted = value * 1.08, power = Math.pow(10, Math.floor(Math.log(wanted) / Math.LN10)), n = wanted / power;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * power;
  }
  // The outline of the area under a line, from the first point at the bottom to the last, in a box of `width` by `height`; "" with fewer than two numbers.
  function encAreaPath(values, width, height, top) {
    var list = (values || []).filter(function (v) { return typeof v === "number"; });
    if (list.length < 2 || !(top > 0)) { return ""; }
    var points = list.map(function (v, i) { return (i * width / (list.length - 1)).toFixed(1) + "," + (height - Math.min(1, Math.max(0, v / top)) * height).toFixed(1); });
    return "M0," + height + " L" + points.join(" L") + " L" + width + "," + height + " Z";
  }
  function encTracePoints(values, width, height, top) {
    var list = (values || []).filter(function (v) { return typeof v === "number"; });
    if (list.length < 2 || !(top > 0)) { return ""; }
    return list.map(function (v, i) { return (i * width / (list.length - 1)).toFixed(1) + "," + (height - Math.min(1, Math.max(0, v / top)) * height).toFixed(1); }).join(" ");
  }
  // How far back a chart reaches, in words for the title ("5 minutes") and short for the axis ("5 min ago").
  function encSpanWords(ms) {
    var seconds = Math.max(1, Math.round(ms / 1000));
    if (seconds < 90) { return seconds + (seconds === 1 ? " second" : " seconds"); }
    var minutes = Math.round(seconds / 60);
    return minutes + (minutes === 1 ? " minute" : " minutes");
  }
  function encSpanShort(ms) {
    var seconds = Math.max(1, Math.round(ms / 1000));
    return seconds < 90 ? seconds + " s ago" : Math.round(seconds / 60) + " min ago";
  }
  // The same figure for a chart's grid line, without trailing zeros: 20 Mbit/s, 2.5 Mbit/s, 750 kbit/s.
  function encKbpsShort(kbps) {
    if (typeof kbps !== "number") { return ""; }
    if (kbps < 1000) { return Math.round(kbps) + " kbit/s"; }
    return String(Math.round(kbps / 100) / 10) + " Mbit/s";
  }
  function encSum(list, field) {
    var total = null;
    (list || []).forEach(function (item) { if (item && typeof item[field] === "number") { total = (total === null ? 0 : total) + item[field]; } });
    return total;
  }
  function encDistinct(list, field) {
    var seen = [];
    (list || []).forEach(function (item) { var v = item && item[field]; if (v && seen.indexOf(v) < 0) { seen.push(v); } });
    return seen;
  }
  // The verdict word and its level for the header of an open encoder. The words are the ones the folded row already says; this one is plainer.
  function encVerdict(e) {
    // An information-only unit (the ZowieBox, not critical broadcast equipment): the verdict is what it is DOING, and nothing it says is ever an alarm, so no level here is warning or critical.
    if (e.informational) {
      if (e.state === "no_answer") { return {word: "No answer", level: "nodata"}; }
      if (e.state === "login_refused") { return {word: "Login refused", level: "nodata"}; }
      if (e.state === "waiting") { return {word: "Waiting", level: "nodata"}; }
      if (e.state === "unknown") { return {word: "No report", level: "nodata"}; }
      return {word: (e.activity && e.activity.word) || "Online", level: "ok"};
    }
    if (e.state === "no_answer") { return {word: "No answer", level: "critical"}; }
    if (e.state === "login_refused") { return {word: "Login refused", level: "warning"}; }
    if (e.state === "unknown") { return {word: "No report", level: "nodata"}; }
    if (e.level === "critical") { return {word: "Critical", level: "critical"}; }
    if (e.level === "warning") { return {word: "Attention", level: "warning"}; }
    if (e.level === "ok") { return {word: "Healthy", level: "ok"}; }
    return {word: "No data", level: "nodata"};
  }
  // The four headline figures, each from what the unit really reports. Only the Site C unit reports an actual bitrate; the three small ones report their target, and say so.
  function encKpis(e) {
    var streams = e.streams || [], inputs = e.inputs || [], actual = encSum(streams, "actual_kbps"), target = encSum(streams, "target_kbps"), kpis = [];
    if (actual !== null) { kpis.push({label: "Bitrate", value: encKbps(actual), sub: target !== null ? "of " + encKbps(target) + " target" : ""}); }
    else if (target !== null) { kpis.push({label: "Bitrate (target)", value: encKbps(target), sub: ""}); }
    else { kpis.push({label: "Bitrate", value: "not reported", sub: ""}); }
    var sizes = encDistinct(streams, "size");
    if (!sizes.length) { sizes = encDistinct(inputs, "size"); }
    kpis.push({label: "Resolution", value: sizes.length ? sizes[0] : "not reported", sub: sizes.length > 1 ? "and " + sizes.slice(1).join(", ") : ""});
    var fps = encDistinct(streams, "fps"), locked = inputs.filter(function (i) { return i.locked === true; }).length, known = inputs.filter(function (i) { return i.locked === true || i.locked === false; }).length;
    kpis.push({label: "Frame rate", value: fps.length ? fps[0] + " fps" : "not reported", sub: known ? locked + " of " + known + " " + uiNoun(known, "input") + " locked" : ""});
    var codecs = encDistinct(streams, "codec"), audio = inputs.filter(function (i) { return typeof i.audio_hz === "number"; })[0];
    kpis.push({label: "Codec", value: codecs.length ? codecs.join(" / ") : "not reported", sub: audio ? "Audio " + (audio.audio_hz / 1000) + " kHz" : ""});
    return kpis;
  }
  // Which series the one chart shows: the total bitrate when the unit reports it, else the CPU (0 to 100); null when neither is known. `values` are the recent numbers kept for it.
  function encChartSpec(e, store) {
    var d = e.device || {}, total = encSum(e.streams, "actual_kbps");
    if (total !== null) {
      var kept = (store[e.key + ":total"] || {}).values || [], top = encNiceTop(Math.max.apply(null, kept.concat([total])));
      return {id: e.key + ":total", name: "Bitrate", top: top, say: encKbps, topLabel: encKbpsShort(top), midLabel: encKbpsShort(top / 2), values: kept, times: (store[e.key + ":total"] || {}).times || []};
    }
    if (typeof d.cpu_pct === "number") {
      var cpu = (store[e.key + ":cpu"] || {});
      return {id: e.key + ":cpu", name: "CPU", top: 100, say: function (v) { return Math.round(v) + "%"; }, topLabel: "100%", midLabel: "50%", values: cpu.values || [], times: cpu.times || []};
    }
    return null;
  }
  // Why an encoder is not simply healthy, as [{level, text}]: its state, old numbers, and the problems the feed found. EMPTY when all is well: a healthy encoder shows only its verdict.
  function encReasons(e) {
    var list = [];
    if (e.informational) {
      // Plain lines in the muted colour, never amber or red: what the box says about itself and how old the numbers are.
      if (e.state === "no_answer") { list.push({level: "nodata", text: "The unit did not answer the last readings; these are the last numbers it gave"}); }
      if (e.state === "login_refused") { list.push({level: "nodata", text: "The unit turned the saved login away, so it is tried only once a minute"}); }
      if (e.state === "unknown") { list.push({level: "nodata", text: "No reading of this unit has reached this page yet"}); }
      if (e.stale && typeof e.age_s === "number") { list.push({level: "nodata", text: "Last numbers are " + encOld(e.age_s)}); }
      (e.notes || []).forEach(function (n) { list.push({level: "nodata", text: String(n)}); });
      return list;
    }
    if (e.state === "no_answer") { list.push({level: "critical", text: "The encoder did not answer the last readings"}); }
    if (e.state === "login_refused") { list.push({level: "warning", text: "The encoder turned the saved login away, so it is read only once a minute"}); }
    if (e.state === "unknown") { list.push({level: "nodata", text: "No studio PC has sent a reading of this encoder yet"}); }
    if (e.stale && typeof e.age_s === "number") { list.push({level: "warning", text: "Last numbers are " + encOld(e.age_s)}); }
    (e.problems || []).forEach(function (p) { list.push({level: "warning", text: String(p)}); });
    return list;
  }
  // How many of an encoder's pushes (its RTMP and SRT-caller outputs) are connected. total is 0 when it has none.
  function encPushes(e) {
    var connected = 0, total = 0;
    (e.streams || []).forEach(function (s) {
      (s.outputs || []).forEach(function (o) {
        if (o.kind === "rtmp" || o.kind === "srt_caller") { total += 1; if (o.state === "connected") { connected += 1; } }
      });
    });
    return {connected: connected, total: total};
  }
  // The one line on a closed "Device and input" fold: CPU, temperature, and how many inputs hold their signal.
  function encDeviceLine(e) {
    var d = e.device || {}, inputs = e.inputs || [], parts = [];
    if (typeof d.cpu_pct === "number") { parts.push("CPU " + d.cpu_pct + "%"); }
    if (typeof d.temp_c === "number") { parts.push(d.temp_c + " C"); }
    var known = inputs.filter(function (i) { return i.locked === true || i.locked === false; }).length;
    var locked = inputs.filter(function (i) { return i.locked === true; }).length;
    if (known) { parts.push(locked + " of " + known + " " + uiNoun(known, "input") + " locked"); }
    return parts.join(", ");
  }
  // The one line on a closed "Stream status" fold: the verdict word, the total bitrate (or the target, for a unit that reports only that) and how many pushes are connected.
  function encStatusLine(e) {
    var parts = [encVerdict(e).word], actual = encSum(e.streams, "actual_kbps"), target = encSum(e.streams, "target_kbps"), pushes = encPushes(e);
    if (actual !== null) { parts.push(encKbps(actual)); }
    else if (target !== null) { parts.push(encKbps(target) + " target"); }
    if (pushes.total) { parts.push(pushes.connected + " of " + pushes.total + " " + uiNoun(pushes.total, "push") + " connected"); }
    return parts.join(", ");
  }
  function encGroup(address) { return String(address || "").replace(/^[a-z]+:\/\/@?/, ""); }
  // What the studio PCs hear of a multicast group, from the Zixi Feed card's own block (the same group, written there with its scheme in front).
  function encArrival(address, block) {
    var found = null;
    ((block && block.streams) || []).forEach(function (s) { if (s && encGroup(s.address) === address) { found = s; } });
    if (!found) { return "No report from the studio PCs for this group"; }
    return "Arriving at the studio PCs: " + Number(found.mbit_per_s).toFixed(1) + " Mbit/s, " + found.word;
  }
  function encAge(seconds) {
    if (typeof seconds !== "number") { return "never read"; }
    if (seconds <= 1) { return "just read"; }
    return seconds < 120 ? seconds + " s ago" : Math.floor(seconds / 60) + " min ago";
  }
  function encOld(seconds) { return seconds < 120 ? seconds + " s old" : Math.floor(seconds / 60) + " min old"; }
  function encWord(state) { return String(state || "").replace(/_/g, " "); }

  // ---- Drawing. ----
  var ENC_SVG = "http://www.w3.org/2000/svg";
  function encSvg(tag, attrs) {
    var node = document.createElementNS(ENC_SVG, tag);
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, attrs[name]); });
    return node;
  }
  // The small round icons of the messages and of the verdict: a tick, an exclamation mark in a triangle, a cross. Drawn from fixed shapes, never from anything an encoder said.
  function encIcon(kind) {
    var svg = encSvg("svg", {viewBox: "0 0 20 20", fill: "none", stroke: "currentColor", "stroke-width": "1.8", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false"});
    if (kind === "check") { svg.appendChild(encSvg("path", {d: "M5.5 10.5 L8.7 13.7 L14.8 6.8"})); }
    else if (kind === "cross") { svg.appendChild(encSvg("path", {d: "M6.5 6.5 L13.5 13.5 M13.5 6.5 L6.5 13.5"})); }
    else if (kind === "dot") { svg.appendChild(encSvg("circle", {cx: "10", cy: "10", r: "2.2"})); }
    else { svg.appendChild(encSvg("path", {d: "M10 3.5 L17.5 16.5 H2.5 Z"})); svg.appendChild(encSvg("path", {d: "M10 8.5 V12.2 M10 14.4 V14.5"})); }
    return svg;
  }
  function encLevelIcon(level) { return level === "ok" ? "check" : (level === "critical" ? "cross" : (level === "nodata" ? "dot" : "warn")); }
  function encSection(parent, title) {
    var box = vzEl("div", "enc-section");
    box.appendChild(vzEl("h4", "enc-title", title));
    parent.appendChild(box);
    return box;
  }
  function encBar(actual, target) {
    var percent = encTargetPercent(actual, target);
    if (percent === null) { return null; }
    var track = vzEl("div", "enc-bar"), fill = vzEl("i", "");
    fill.setAttribute("style", "width:" + Math.min(100, percent) + "%");
    track.appendChild(fill);
    return track;
  }
  function encFact(list, name, value) {
    if (value === null || value === undefined || value === "") { return; }
    list.appendChild(vzEl("dt", "", name));
    list.appendChild(vzEl("dd", "", String(value)));
  }
  function encFigure(parent, label, value, sub) {
    var box = vzEl("div", "enc-fig");
    box.appendChild(vzEl("div", "enc-fig-label", label));
    box.appendChild(vzEl("div", "enc-fig-value", value));
    if (sub) { box.appendChild(vzEl("div", "enc-fig-sub", sub)); }
    parent.appendChild(box);
  }
  // Keeps the two small histories behind the chart: one new number for each new reading, and only while the encoder is answering.
  function encRecord(e) {
    if (e.state !== "online") { return; }
    var d = e.device || {}, total = encSum(e.streams, "actual_kbps"), now = Date.now();
    if (typeof d.cpu_pct === "number") { encHistoryAdd(encHistory, e.key + ":cpu", e.seq, d.cpu_pct, ENC_HISTORY_POINTS, now); }
    if (total !== null) { encHistoryAdd(encHistory, e.key + ":total", e.seq, total, ENC_HISTORY_POINTS, now); }
  }
  function encHealth(parent, e) {
    var verdict = encVerdict(e), box = vzEl("div", "enc-health enc-lv-" + verdict.level), badge = vzEl("span", "enc-badge"), d = e.device || {};
    badge.appendChild(encIcon(encLevelIcon(verdict.level)));
    box.appendChild(badge);
    box.appendChild(vzEl("span", "enc-health-word", verdict.word));
    box.appendChild(vzEl("span", "enc-health-meta", d.uptime ? "Up " + d.uptime : ""));
    if (e.role) { box.appendChild(vzEl("p", "enc-health-role", e.role)); }
    var reasons = encReasons(e);
    if (reasons.length) {
      var list = vzEl("ul", "enc-reasons");
      reasons.forEach(function (r) { list.appendChild(vzEl("li", "enc-lv-" + r.level, r.text)); });
      box.appendChild(list);
    }
    parent.appendChild(box);
  }
  function encKpiRow(parent, e) {
    var row = vzEl("div", "enc-kpis");
    encKpis(e).forEach(function (k) {
      var tile = vzEl("div", "enc-kpi");
      tile.appendChild(vzEl("div", "enc-kpi-label", k.label));
      tile.appendChild(vzEl("div", "enc-kpi-value", k.value));
      if (k.sub) { tile.appendChild(vzEl("div", "enc-kpi-sub", k.sub)); }
      row.appendChild(tile);
    });
    parent.appendChild(row);
  }
  function encChart(parent, e) {
    var spec = encChartSpec(e, encHistory);
    if (!spec) { return; }
    var box = vzEl("div", "enc-chart"), plot = vzEl("div", "enc-plot"), usable = spec.values.filter(function (v) { return typeof v === "number"; });
    var first = spec.times.length ? spec.times[0] : null, span = typeof first === "number" ? Math.max(0, Date.now() - first) : 0;
    box.appendChild(vzEl("h4", "enc-chart-title", spec.name + (usable.length > 1 && span > 0 ? ", last " + encSpanWords(span) : ", recent readings")));
    if (usable.length > 1) {
      var svg = encSvg("svg", {viewBox: "0 0 " + ENC_PLOT_W + " " + ENC_PLOT_H, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false"});
      svg.appendChild(encSvg("path", {"class": "enc-area", d: encAreaPath(usable, ENC_PLOT_W, ENC_PLOT_H, spec.top)}));
      svg.appendChild(encSvg("polyline", {"class": "enc-trace", points: encTracePoints(usable, ENC_PLOT_W, ENC_PLOT_H, spec.top)}));
      plot.appendChild(svg);
      var topLine = vzEl("div", "enc-grid"), midLine = vzEl("div", "enc-grid");
      topLine.setAttribute("style", "top:0");
      topLine.appendChild(vzEl("span", "", spec.topLabel));
      midLine.setAttribute("style", "top:50%");
      midLine.appendChild(vzEl("span", "", spec.midLabel));
      plot.appendChild(topLine);
      plot.appendChild(midLine);
      plot.setAttribute("role", "img");
      plot.setAttribute("aria-label", spec.name + " over " + (span > 0 ? "the last " + encSpanWords(span) : "the recent readings") + ": now " + spec.say(usable[usable.length - 1]) + ", highest " + spec.say(Math.max.apply(null, usable)) + ", lowest " + spec.say(Math.min.apply(null, usable)));
    } else {
      plot.appendChild(vzEl("p", "enc-wait", "Collecting readings ..."));
    }
    box.appendChild(plot);
    var axis = vzEl("div", "enc-axis");
    axis.appendChild(vzEl("span", "", usable.length > 1 && span > 0 ? encSpanShort(span) : ""));
    axis.appendChild(vzEl("span", "", usable.length > 1 ? "Now" : ""));
    box.appendChild(axis);
    parent.appendChild(box);
  }
  function encOutputs(item, outputs) {
    (outputs || []).forEach(function (o) {
      var row = vzEl("div", "enc-out-row");
      row.appendChild(vzEl("span", "", o.label || ""));
      row.appendChild(vzEl("span", "enc-where", o.where || ""));
      row.appendChild(vzEl("span", "enc-chip enc-st-" + String(o.state || ""), encWord(o.state)));
      row.appendChild(vzEl("span", "enc-rate", typeof o.kbps === "number" ? encKbps(o.kbps) : ""));
      item.appendChild(row);
    });
  }
  function encStreams(parent, e) {
    var streams = e.streams || [];
    if (!streams.length) { return; }
    var box = encSection(parent, e.informational ? "Streams" : "Outputs"), list = vzEl("div", "enc-streams");
    streams.forEach(function (s) {
      var item = vzEl("div", "enc-stream"), head = vzEl("div", "enc-stream-head");
      head.appendChild(vzEl("b", "", s.label));
      head.appendChild(vzEl("span", "", [s.codec, s.size, s.fps ? s.fps + " fps" : ""].filter(Boolean).join(", ")));
      item.appendChild(head);
      var rate;
      if (s.direction === "in") { rate = [s.status || "", typeof s.actual_kbps === "number" ? "Receiving " + encKbps(s.actual_kbps) : ""].filter(Boolean).join(", "); }      // decoded: it comes in, there is no target
      else { rate = typeof s.actual_kbps === "number" ? "Actual " + encKbps(s.actual_kbps) + " of target " + encKbps(s.target_kbps) : "Target " + encKbps(s.target_kbps); }
      item.appendChild(vzEl("div", "enc-note", rate));
      var bar = s.direction === "in" ? null : encBar(s.actual_kbps, s.target_kbps);
      if (bar) { item.appendChild(bar); }
      if (typeof s.backlog_kb === "number" && s.backlog_kb > 0) { item.appendChild(vzEl("div", "enc-note", "Send backlog " + s.backlog_kb + " KB, " + uiPlural(s.backlog_frames || 0, "frame"))); }
      encOutputs(item, s.outputs);
      list.appendChild(item);
    });
    box.appendChild(list);
    if (e.hidden_streams > 0) { box.appendChild(vzEl("div", "enc-small", uiPlural(e.hidden_streams, "stream") + " not in use")); }
  }
  function encZixi(parent, e) {
    var z = e.zixi;
    if (!z || !(z.feeds || []).length) { return; }
    var box = encSection(parent, "Zixi multicast feed"), list = vzEl("div", "enc-streams"), site_c = uiState.lastData ? uiState.lastData.site_c_feed : null;
    z.feeds.forEach(function (f) {
      var item = vzEl("div", "enc-stream"), head = vzEl("div", "enc-stream-head");
      head.appendChild(vzEl("b", "", f.address));
      head.appendChild(vzEl("span", "", f.label));
      item.appendChild(head);
      item.appendChild(vzEl("div", "enc-note", "Encoder sending " + encKbps(f.actual_kbps) + " of target " + encKbps(f.target_kbps)));
      var bar = encBar(f.actual_kbps, f.target_kbps);
      if (bar) { item.appendChild(bar); }
      item.appendChild(vzEl("div", "enc-note", encArrival(f.address, site_c)));
      list.appendChild(item);
    });
    box.appendChild(list);
    var facts = vzEl("dl", "enc-facts");
    encFact(facts, "UDP packets sent per second", typeof z.packets_per_s === "number" ? Math.round(z.packets_per_s) : "counting ...");
    encFact(facts, "UDP packets dropped", z.dropped === undefined ? null : z.dropped + (typeof z.dropped_delta === "number" && z.dropped_delta > 0 ? " (+" + z.dropped_delta + " since the last reading)" : ""));
    encFact(facts, "UDP packets unsent", z.unsent);
    box.appendChild(facts);
    if (z.note) { box.appendChild(vzEl("div", "enc-small", z.note)); }
  }
  function encInputs(parent, e) {
    var inputs = e.inputs || [];
    if (!inputs.length) { return; }
    var box = encSection(parent, inputs.length > 1 ? "Inputs" : "Input");
    inputs.forEach(function (i) {
      var row = vzEl("div", "enc-in-row");
      row.appendChild(vzEl("b", "", "Input " + i.n));
      var rate = typeof i.fps_measured === "number" ? "Frame rate " + i.fps_measured.toFixed(1) + (i.fps_nominal ? " of " + i.fps_nominal.toFixed(1) + " due" : "") : (i.fps_nominal ? "Frame rate " + i.fps_nominal.toFixed(1) + " due" : "");
      var lost = typeof i.lost === "number" ? "Lost frames " + i.lost + (typeof i.lost_delta === "number" && i.lost_delta > 0 ? " (+" + i.lost_delta + ")" : "") : "";
      var audio = typeof i.audio_hz === "number" ? "Audio " + (i.audio_hz / 1000) + " kHz" : "";
      var lock = i.locked === true ? "locked" : (i.locked === false ? "NO LOCK" : "");
      row.appendChild(vzEl("span", "", [i.size || "size not reported", lock, rate, lost, audio].filter(Boolean).join(", ")));
      box.appendChild(row);
    });
  }
  function encDevice(parent, e) {
    var d = e.device;
    if (!d) { return; }
    var box = encSection(parent, "Device"), chips = vzEl("div", "enc-chips");
    if (typeof d.cpu_pct === "number") { encFigure(chips, "CPU", d.cpu_pct + "%", ""); }
    if (typeof d.temp_c === "number") { encFigure(chips, "Temperature", d.temp_c + " C", ""); }
    if (typeof d.mem_used_pct === "number") {
      var mb = function (kb) { return Math.round(kb / 1024) + " MB"; };
      encFigure(chips, "Memory", d.mem_used_pct + "% used", (typeof d.mem_total_kb === "number" && typeof d.mem_free_kb === "number") ? mb(d.mem_total_kb - d.mem_free_kb) + " of " + mb(d.mem_total_kb) : "");
    }
    if (d.uptime) { encFigure(chips, "Uptime", d.uptime, ""); }
    encFigure(chips, "Network", d.net || "not reported", typeof d.net_per_s === "number" ? d.net_per_s + " packets/s" : "");
    if (d.udp) {
      var udp = d.udp, delta = typeof udp.dropped_delta === "number" && udp.dropped_delta > 0 ? " (+" + udp.dropped_delta + ")" : "";
      encFigure(chips, "UDP packets", typeof udp.sent_per_s === "number" ? Math.round(udp.sent_per_s) + " / s" : "counting ...", "dropped " + (udp.dropped === null || udp.dropped === undefined ? "?" : udp.dropped) + delta + ", unsent " + (udp.unsent === null || udp.unsent === undefined ? "?" : udp.unsent));
    }
    box.appendChild(chips);
  }
  // One fold of an open encoder. It remembers whether the person opened or closed it (the card is redrawn with every frame), and its closed bar keeps a one-line state, coloured for the
  // verdict, so an alarm shows without opening anything. `defaultOpen` is only the first state.
  function encFold(parent, e, part, title, line, level, defaultOpen, fill) {
    var id = e.key + ":" + part, fold = vzEl("details", "enc-more enc-fold-" + part), bar = vzEl("summary", ""), body = vzEl("div", "enc-more-body");
    fold.open = encOpen[id] === undefined ? defaultOpen : !!encOpen[id];
    fold.addEventListener("toggle", function () { encOpen[id] = fold.open; });
    bar.appendChild(vzEl("span", "enc-fold-title", title));
    bar.appendChild(vzEl("span", "enc-fold-line enc-lv-" + level, line));
    fold.appendChild(bar);
    fill(body);
    fold.appendChild(body);
    parent.appendChild(fold);
  }
  // First fold, in the owner's order: the device (its figures and facts), then the inputs it is given.
  function encDeviceAndInput(parent, e) {
    encFold(parent, e, "dev", "Device and input", encDeviceLine(e), "nodata", false, function (body) {
      var facts = vzEl("dl", "enc-facts"), d = e.device || {};
      encDevice(body, e);
      encInputs(body, e);
      encFact(facts, "Carries", e.role);
      encFact(facts, "Hardware", d.model);
      encFact(facts, "Firmware", d.version);
      encFact(facts, "Built", d.build);
      encFact(facts, "Last reading", typeof e.age_s === "number" ? encAge(e.age_s) : null);
      if (!body.children.length && !facts.children.length) { body.appendChild(vzEl("p", "enc-small", "No reading of the device yet")); }
      body.appendChild(facts);
    });
  }
  // The ZowieBox's services: every function the unit offers (encode, push, NDI, decode, its servers, network, camera control, storage, system), each with its own plain state and the facts the unit gives
  // about it. States are words only (on, idle, off, not read); none of them is an alarm.
  var ENC_SERVICE_WORDS = {on: "On", idle: "Idle", off: "Off", unknown: "Not read"};
  function encServicesLine(e) {
    var counts = {on: 0, idle: 0, off: 0, unknown: 0};
    (e.services || []).forEach(function (s) { if (counts[s.state] !== undefined) { counts[s.state] += 1; } });
    return counts.on + " on, " + counts.idle + " idle, " + counts.off + " off" + (counts.unknown ? ", " + counts.unknown + " not read" : "");
  }
  function encServices(parent, e) {
    var list = e.services || [];
    if (!list.length) { return; }
    encFold(parent, e, "svc", "Services", encServicesLine(e), "nodata", false, function (body) {
      list.forEach(function (s) {
        var item = vzEl("div", "enc-stream"), head = vzEl("div", "enc-stream-head");
        head.appendChild(vzEl("b", "", s.name));
        head.appendChild(vzEl("span", "enc-chip enc-st-" + String(s.state || "unknown").replace(/[^a-z_]/g, ""), ENC_SERVICE_WORDS[s.state] || "Not read"));
        item.appendChild(head);
        if (s.line) { item.appendChild(vzEl("div", "enc-note", s.line)); }
        var facts = vzEl("dl", "enc-facts");
        (s.items || []).forEach(function (pair) { if (Array.isArray(pair)) { encFact(facts, pair[0], pair[1]); } });
        if (facts.children.length) { item.appendChild(facts); }
        body.appendChild(item);
      });
    });
  }
  // Second fold: how the stream is doing, with the healthy verdict first, then the headline figures, the chart and every output with its bitrate.
  function encStreamStatus(parent, e) {
    encFold(parent, e, "stat", e.informational ? "Activity" : "Stream status", encStatusLine(e), encVerdict(e).level, true, function (body) {
      encHealth(body, e);
      encKpiRow(body, e);
      encChart(body, e);
      encStreams(body, e);
      encZixi(body, e);
    });
  }
  function encItem(e) {
    var level = e.level || "nodata", item = vzEl("details", "enc-item enc-" + level), row = vzEl("summary", "enc-row");
    item.open = !!encOpen[e.key];
    item.addEventListener("toggle", function () { encOpen[e.key] = item.open; });
    row.appendChild(vzEl("span", "enc-dot"));
    row.appendChild(vzEl("span", "enc-name", e.title || e.key));
    row.appendChild(vzEl("span", "enc-word", e.word || ""));
    row.appendChild(vzEl("span", "enc-line", e.headline || ""));
    item.appendChild(row);
    encRecord(e);
    var detail = vzEl("div", "enc-detail");
    encDeviceAndInput(detail, e);
    encStreamStatus(detail, e);
    encServices(detail, e);
    item.appendChild(detail);
    return item;
  }
  function renderEncoders(block) {
    var card = document.getElementById("enc-panel");
    if (!card) { return; }
    if (!block || !Array.isArray(block.encoders)) { card.hidden = true; return; }       // the standby, a node with no encoder login, or an older listener: no card
    card.hidden = false;
    card.className = block.level === "critical" ? "vz enc enc-bad" : "vz " + (block.level === "warning" ? "vz-warning" : (block.level === "ok" ? "vz-ok" : "vz-nodata")) + " enc";
    document.getElementById("enc-headline").textContent = block.summary || "";
    var body = document.getElementById("enc-body");
    body.textContent = "";
    block.encoders.forEach(function (e) { if (e) { body.appendChild(encItem(e)); } });
  }
  // ==== Encoders card (end)
"""
