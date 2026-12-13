# File:         glass.py
# Purpose:      The "liquid glass" look of every page (the owner's request, 2026-11-19: "the whole app to have this liquid glass feel like apple design"; he chose the DARK ground).
#               It is one stylesheet laid on top of each page's own styles, so the pages keep every class, id and script they already have: only how they look changes.
#               The recipe, in plain words:
#                 1. A ground with real light in it (soft blue, orange and violet glows on near-black) so the glass has something to catch.
#                 2. Panels are translucent frosted glass: a see-through fill, a bright thin edge, a highlight along the top, and a two-layer soft shadow.
#                 3. Only the floating top bar and the pill controls are truly blurred (they sit over scrolling content). Most panels are NOT blurred: this page runs all day with
#                    bars and pulses moving, and blurring twenty cards on every frame would cost more than it gives. Over a smooth glow a see-through fill looks the same.
#                 4. System font stack, gentler letter spacing, rounder corners, springy press and hover feedback.
#                 5. Fallbacks: no blur support, "reduce transparency" and "reduce motion" all give a solid, calm version. Alarm colours and the alarm shapes are NOT touched.
# Inputs:       None.
# Outputs:      STYLE (the dashboard and the topology map), OFFLINE_STYLE (the reconnecting page), and PAGE_STYLE (the control, sign-in, staff and matrix pages), each a plain
#               string of CSS that the page builders place after their own styles.
# Dependencies: None. No outside resource: the system fonts only.

STYLE = r"""
/* liquid-glass */
:root {
  --font:-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", system-ui, Roboto, "Helvetica Neue", Arial, sans-serif;
  --radius:22px;
  --radius-sm:14px;
  --feed-ink-rgb:245,152,92;
  --muted:#a2b0c4;   /* secondary text, a step lighter than before: over glass it needs more contrast (measured against the rendered page, WCAG AA 4.5:1) */
  --faint:#6f7e94;
  --glass-edge:rgba(255,255,255,.15);
  --glass-edge-soft:rgba(255,255,255,.09);
  --glass-fill:linear-gradient(155deg, rgba(255,255,255,.115) 0%, rgba(255,255,255,.036) 38%, rgba(255,255,255,.02) 62%, rgba(255,255,255,.06) 100%), rgba(12,18,30,.5);
  --glass-well:rgba(2,5,10,.34);
  --shadow:0 2px 6px rgba(0,0,0,.3), 0 24px 60px rgba(0,0,0,.4);
  --spring:cubic-bezier(.32,.72,0,1);
  --ease:cubic-bezier(.25,1,.5,1);
}

/* 1. the ground: light to catch, no grid lines */
html { background:#05070c; }
body { background:transparent; }
body::before {
  content:""; position:fixed; inset:-12vmax; z-index:-1; pointer-events:none;
  background:
    radial-gradient(46vmax 38vmax at 12% 6%, rgba(64,168,255,.5), transparent 68%),
    radial-gradient(40vmax 34vmax at 92% 10%, rgba(255,138,42,.36), transparent 68%),
    radial-gradient(52vmax 42vmax at 74% 98%, rgba(112,90,255,.4), transparent 68%),
    radial-gradient(36vmax 30vmax at 4% 84%, rgba(32,204,168,.22), transparent 68%);
}
@media (prefers-reduced-motion:no-preference) {
  body::before { animation:glassDrift 52s ease-in-out infinite alternate; }
}
@keyframes glassDrift { from { transform:translate3d(-1.5%, -1%, 0) scale(1); } to { transform:translate3d(1.5%, 1.2%, 0) scale(1.06); } }

/* 2. panels: frosted glass (a see-through fill, a bright edge, a highlight along the top, two soft shadows) */
.banner, .counter, .vitals, .endpoint-tile, .incident-feed, .topology-wrap, .toolbar {
  border:1px solid var(--glass-edge);
  border-radius:var(--radius);
  background:var(--glass-fill);
  box-shadow:var(--shadow), inset 0 1px 0 rgba(255,255,255,.22), inset 0 -1px 0 rgba(0,0,0,.28);
}
.endpoint-tile::before { height:1px; opacity:.9; }
/* the row of buttons under the header (alarm sound, silence siren, keep screen on, staff sign in, shift, install, the stream state) is ONE box, not a scatter of loose pills (his words, 2026-11-23: "all this should also be in a unique single box") */
.toolbar { padding:8px 10px; gap:8px; }
.screen {
  border-radius:16px; border-color:var(--glass-edge-soft);
  background:linear-gradient(180deg, rgba(var(--tone),.12), rgba(0,0,0,.14)), var(--glass-well);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.06);
}
.details-panel { background:rgba(0,0,0,.18); }
.event-item, .incident-entry { background:rgba(255,255,255,.045); border-color:var(--glass-edge-soft); }
.tile-footer { border-top-color:var(--glass-edge-soft); }

/* feed-glass */
/* the Site C, Encoders and Zixi cards: the same glass, tinted with the feed's burnt orange (the colour he asked for stays) */
.vz {
  border-color:rgba(var(--feed-ink-rgb), .36);
  border-radius:var(--radius);
  background:linear-gradient(180deg, rgba(var(--feed-rgb), .24), rgba(var(--feed-rgb), .06) 200px), var(--glass-fill);
  box-shadow:var(--shadow), inset 0 1px 0 rgba(255,210,170,.22);
}
.vz-summary { box-shadow:inset 0 1px 0 rgba(255,255,255,.2); }
.vz-tile { border-color:rgba(var(--feed-ink-rgb), .26); background:linear-gradient(180deg, rgba(var(--feed-rgb), .16), rgba(var(--feed-rgb), .05)); }
.enc-item {
  border-color:rgba(var(--feed-ink-rgb), .28);
  background:linear-gradient(180deg, rgba(var(--feed-rgb), .14), rgba(var(--feed-rgb), .04)), rgba(10,16,26,.66);
}
.zx-note { border-color:rgba(var(--feed-ink-rgb), .26); background:rgba(var(--feed-rgb), .1); }
.enc-more { border-color:rgba(var(--feed-ink-rgb), .26); background:rgba(4,8,14,.3); }   /* an inner well is darker than the glass around it (glass never stacks on glass) */
/* end feed-glass */

/* 3. the top bar floats over the page as a frosted capsule (the one place where scrolling content passes beneath, so the one place that truly blurs) */
.topbar {
  position:relative; z-index:40; margin-bottom:20px; padding:8px 18px 8px 14px;       /* NOT pinned: it scrolls away with the page (the owner, 2026-11-22: it must not follow the screen when scrolling) */
  border:1px solid var(--glass-edge); border-radius:26px;
  background:linear-gradient(180deg, rgba(255,255,255,.1), rgba(255,255,255,.03)), rgba(14,20,32,.52);
  -webkit-backdrop-filter:blur(28px) saturate(180%); backdrop-filter:blur(28px) saturate(180%);
  box-shadow:0 2px 6px rgba(0,0,0,.28), 0 18px 44px rgba(0,0,0,.36), inset 0 1px 0 rgba(255,255,255,.2);
}
.nav {
  border-color:var(--glass-edge); background:rgba(255,255,255,.06); box-shadow:inset 0 1px 0 rgba(255,255,255,.1);
  -webkit-backdrop-filter:blur(16px) saturate(160%); backdrop-filter:blur(16px) saturate(160%);
}
.nav a { color:var(--text-2); transition:color .2s var(--ease), background .25s var(--ease), box-shadow .25s var(--ease); }
.nav a:hover { color:#fff; }
.nav a.active { color:#fff; background:rgba(255,255,255,.17); box-shadow:inset 0 1px 0 rgba(255,255,255,.28), 0 1px 3px rgba(0,0,0,.35); }

/* 4. buttons and chips: pills of glass, with a spring when they are pressed */
button {
  border-color:var(--glass-edge); background:rgba(255,255,255,.07); box-shadow:inset 0 1px 0 rgba(255,255,255,.14);
  transition:background .2s var(--ease), border-color .2s var(--ease), color .2s var(--ease), transform .18s var(--spring);
}
button:hover { border-color:rgba(255,255,255,.3); color:var(--text); background:rgba(255,255,255,.12); }
button[aria-pressed="true"] { border-color:rgba(var(--orange-rgb), .6); background:rgba(var(--orange-rgb), .16); }
.toolbar button, .toolbar a.staff-link, .toolbar .shift-chip, .pill, .vz-win, .update-chip { border-radius:999px; }
.toolbar button, .toolbar a.staff-link, .toolbar .shift-chip { background:rgba(255,255,255,.06); border-color:var(--glass-edge); box-shadow:inset 0 1px 0 rgba(255,255,255,.12); }
.toolbar button:active, .toolbar a.staff-link:active, .vz-win:active { transform:scale(.96); }
.pill { background:rgba(255,255,255,.06); border-color:var(--glass-edge); }
.badge { border-color:rgba(var(--badge-tone), .5); background:rgba(var(--badge-tone), .14); }

/* 5. type: calmer, a little tighter on the big numbers and titles */
h1, .banner-title { letter-spacing:-.015em; }
.counter-value { letter-spacing:-.03em; }
.eyebrow { font-weight:600; letter-spacing:.1em; }
.endpoint-name { letter-spacing:.01em; }

/* the loading cover and the focus ring keep working; only the ground behind them changes */
.preloader {
  background:
    radial-gradient(46vmax 38vmax at 12% 6%, rgba(64,168,255,.32), transparent 66%),
    radial-gradient(40vmax 34vmax at 92% 10%, rgba(255,138,42,.22), transparent 66%),
    #05070c;
}

/* the topology map: the sci-fi corner brackets, stars, floor grid and glows give way to the same glass */
.holo-stage { background:radial-gradient(900px 420px at 50% 50%, rgba(var(--green-rgb), .09), transparent 64%); }
.holo-stage::before, .holo-stars, .holo-scan { display:none; }
.holo-radar { opacity:.45; }
.holo-node, .holo-core-card {
  border:1px solid rgba(var(--accent), .4); border-radius:var(--radius); background:var(--glass-fill);
  box-shadow:var(--shadow), inset 0 1px 0 rgba(255,255,255,.2), 0 0 30px rgba(var(--accent), .1);
}
.holo-node::before, .holo-node::after, .holo-core-card::before, .holo-core-card::after { display:none; }
.holo-node button { border-radius:var(--radius); }
.holo-tag, .holo-row span:first-child, .holo-core-tag, .holo-stat span { font-family:var(--font); font-weight:650; letter-spacing:.1em; }
.holo-name { font-weight:700; letter-spacing:.03em; text-shadow:none; }
.holo-core-title { font-weight:700; letter-spacing:.22em; text-indent:.22em; text-shadow:none; }
.holo-stat b { font-weight:600; text-shadow:none; }

/* fallbacks: a browser without blur, or a person who asked for less transparency, gets the same layout on solid glass-coloured panels */
@supports not ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))) {
  .topbar, .nav { background:rgba(12,18,30,.94); }
}
@media (prefers-reduced-transparency:reduce) {
  :root { --glass-fill:linear-gradient(180deg, #131c2b, #0d1420); }
  .topbar, .nav { background:#101828; -webkit-backdrop-filter:none; backdrop-filter:none; }
  body::before { opacity:.55; }
}
/* The bar stays fixed at the top at EVERY width (the owner, 2026-11-19: "the first panel fixed, not moving while I scroll"). Below 992 px the old layout stacked it into one tall column (about 220 px
   on a phone), which would eat the screen if it stayed in view, so there it becomes a compact two-row dock: the name and the view switch on the first row, the clocks on the second. */
@media (max-width:992px) {
  .topbar { grid-template-columns:minmax(0, 1fr) auto; gap:4px 10px; margin-bottom:14px; padding:8px 12px 8px 10px; border-radius:22px; }
  .brandline { grid-column:1; gap:9px; }
  .logo-svg { width:32px; height:32px; }
  .brand-text h1 { font-size:16px; }
  .brand-sub { display:none; }
  .nav { grid-column:2; width:auto; }
  .nav a { flex:none; padding:0 13px; font-size:12.5px; }
  .topbar-right { grid-column:1 / -1; justify-content:space-between; gap:8px 12px; }
  .clocks { gap:0 14px; }
  .clock-chip { display:flex; gap:5px; align-items:baseline; text-align:left; }
  .clock-chip .eyebrow { font-size:9px; letter-spacing:.06em; }
  .clock { font-size:12px; letter-spacing:.01em; }
  .live-indicator { font-size:10px; letter-spacing:.1em; }
}
@media (max-width:420px) {
  .brand-text h1 { font-size:14.5px; }
  .nav a { padding:0 10px; }
}
/* end liquid-glass */
"""

OFFLINE_STYLE = r"""
/* liquid-glass */
html { background:#05070c; }
body {
  background:
    radial-gradient(46vmax 38vmax at 12% 6%, rgba(64,168,255,.32), transparent 66%),
    radial-gradient(40vmax 34vmax at 92% 10%, rgba(255,138,42,.22), transparent 66%),
    radial-gradient(52vmax 42vmax at 74% 98%, rgba(112,90,255,.24), transparent 66%),
    #05070c;
  background-attachment:fixed;
  font-family:-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", system-ui, Roboto, "Helvetica Neue", Arial, sans-serif;
}
main {
  padding:34px 28px 26px; border:1px solid rgba(255,255,255,.15); border-radius:28px;
  background:linear-gradient(155deg, rgba(255,255,255,.115), rgba(255,255,255,.036) 40%, rgba(255,255,255,.06)), rgba(12,18,30,.5);
  box-shadow:0 2px 6px rgba(0,0,0,.3), 0 28px 70px rgba(0,0,0,.45), inset 0 1px 0 rgba(255,255,255,.22);
}
h1 { letter-spacing:-.015em; }
button { border-radius:999px; background:rgba(var(--orange-rgb), .16); box-shadow:inset 0 1px 0 rgba(255,255,255,.18); transition:background .2s ease, border-color .2s ease, transform .18s cubic-bezier(.32,.72,0,1); }
button:active { transform:scale(.96); }
@media (prefers-reduced-transparency:reduce) {
  main { background:linear-gradient(180deg, #131c2b, #0d1420); }
}
/* end liquid-glass */
"""

PAGE_STYLE = r"""
/* liquid-glass */
:root {
  --g-fill:linear-gradient(155deg, rgba(255,255,255,.115) 0%, rgba(255,255,255,.036) 38%, rgba(255,255,255,.02) 62%, rgba(255,255,255,.06) 100%), rgba(12,18,30,.5);
  --g-edge:rgba(255,255,255,.15);
  --g-edge-soft:rgba(255,255,255,.1);
  --g-inset:rgba(255,255,255,.045);
  --g-shadow:0 2px 6px rgba(0,0,0,.3), 0 24px 60px rgba(0,0,0,.4);
  --g-spring:cubic-bezier(.32,.72,0,1);
  --g-ease:cubic-bezier(.25,1,.5,1);
}
html { background:#05070c; }
body {
  background:transparent;
  font-family:-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", system-ui, Roboto, "Helvetica Neue", Arial, sans-serif;
}
body::before {
  content:""; position:fixed; inset:-12vmax; z-index:-1; pointer-events:none;
  background:
    radial-gradient(46vmax 38vmax at 12% 6%, rgba(64,168,255,.5), transparent 68%),
    radial-gradient(40vmax 34vmax at 92% 10%, rgba(255,138,42,.36), transparent 68%),
    radial-gradient(52vmax 42vmax at 74% 98%, rgba(112,90,255,.4), transparent 68%),
    radial-gradient(36vmax 30vmax at 4% 84%, rgba(32,204,168,.22), transparent 68%);
}
@media (prefers-reduced-motion:no-preference) {
  body::before { animation:glassDrift 52s ease-in-out infinite alternate; }
}
@keyframes glassDrift { from { transform:translate3d(-1.5%, -1%, 0) scale(1); } to { transform:translate3d(1.5%, 1.2%, 0) scale(1.06); } }

/* panels */
.card {
  border:1px solid var(--g-edge); border-radius:22px; background:var(--g-fill);
  box-shadow:var(--g-shadow), inset 0 1px 0 rgba(255,255,255,.22), inset 0 -1px 0 rgba(0,0,0,.28);
}
details.fold-card > summary { border-radius:22px; }
details.fold-card[open] > summary { border-radius:22px 22px 0 0; border-bottom-color:var(--g-edge-soft); }
.item, .stat, .mx-group, .tbl-wrap, .mx-wrap { border-color:var(--g-edge-soft); border-radius:16px; background:var(--g-inset); }
.tbl-wrap, .mx-wrap { background:rgba(0,0,0,.14); }
table.tbl thead th { background:rgba(255,255,255,.06); border-bottom-color:var(--g-edge-soft); }
table.tbl tbody th, table.tbl tbody td { border-bottom-color:var(--g-edge-soft); }
.bar-track { background:rgba(255,255,255,.07); border-color:var(--g-edge-soft); }
.banner { border-radius:16px; }
details.section, details.sub-fold, .card-head + .card-body { border-top-color:var(--g-edge-soft); }

/* the top bar of the control page: the same floating frosted capsule as the monitor's (it was a full-width box), frosted because the page scrolls beneath it */
.topbar {
  position:relative; top:auto; margin:12px 0 24px; padding:10px 18px 10px 14px;       /* the control page's own rule pinned it; it scrolls away with the page */
  border:1px solid var(--g-edge); border-radius:26px;
  background:linear-gradient(180deg, rgba(255,255,255,.1), rgba(255,255,255,.03)), rgba(14,20,32,.52);
  -webkit-backdrop-filter:blur(28px) saturate(180%); backdrop-filter:blur(28px) saturate(180%);
  box-shadow:0 2px 6px rgba(0,0,0,.28), 0 18px 44px rgba(0,0,0,.36), inset 0 1px 0 rgba(255,255,255,.2);
}
/* not pinned, like the monitor's; on a phone it is a compact dock: the name on the first row, the buttons on the second */
@media (max-width:640px) {
  .topbar { margin:8px 0 14px; padding:8px 12px; border-radius:22px; gap:6px 10px; }
  .mark { width:34px; height:34px; border-radius:11px; }
  .mark svg { width:20px; height:20px; }
  .brand h1 { font-size:1.05rem; }
  .brand .eyebrow { display:none; }
  .topbar { display:grid; grid-template-columns:auto minmax(0, 1fr) auto; align-items:center; }
  .top-actions { display:contents; }
  .mark { grid-column:1; grid-row:1; }
  .brand { grid-column:2; grid-row:1; min-width:0; }
  .top-actions button.btn { grid-column:3; grid-row:1; padding:0 14px; font-size:.82rem; white-space:nowrap; }
  .top-actions .who { grid-column:1 / 3; grid-row:2; min-width:0; padding:6px 10px; font-size:.72rem; justify-self:start; }
  .top-actions a.btn { grid-column:3; grid-row:2; padding:0 12px; font-size:.8rem; white-space:nowrap; }
}
.who, .chip, .pill { border-color:var(--g-edge); background:rgba(255,255,255,.06); }
.mark, .ico { border-color:var(--g-edge); border-radius:14px; box-shadow:inset 0 1px 0 rgba(255,255,255,.2); }

/* buttons: pills of lit glass; the main action is an ice-blue glass pill. They give a little when pressed. */
button, a.btn { border-radius:999px; transition:background .2s var(--g-ease), border-color .2s var(--g-ease), color .2s var(--g-ease), transform .18s var(--g-spring), box-shadow .2s var(--g-ease); }
button { box-shadow:inset 0 1px 0 rgba(255,255,255,.5), 0 6px 18px rgba(0,0,0,.28); }
button:not(:disabled):active, a.btn:active { transform:scale(.97); }
button.quiet, a.btn, button.btn { border:1px solid var(--g-edge); background:rgba(255,255,255,.06); box-shadow:inset 0 1px 0 rgba(255,255,255,.14); }
button.quiet:hover, a.btn:hover, button.btn:hover { background:rgba(255,255,255,.11); }
button.rep-toggle { border-radius:999px; }
button.mx-btn.ctl-btn { border-radius:22px; }
.back a { border-radius:999px; border-color:var(--g-edge); background:rgba(255,255,255,.06); }

/* fields */
input, select { border:1px solid rgba(255,255,255,.16); border-radius:14px; background:rgba(0,0,0,.28); box-shadow:inset 0 1px 2px rgba(0,0,0,.3); transition:border-color .2s var(--g-ease), box-shadow .2s var(--g-ease); }
input:focus, select:focus { border-color:rgba(108,200,242,.7); box-shadow:0 0 0 4px rgba(108,200,242,.2); }

/* type */
h1, h2, .card-head h2, .nodes h2 { letter-spacing:-.015em; }

/* the warning that sits over the page */
.idle-warning { border-radius:20px; -webkit-backdrop-filter:blur(22px) saturate(160%); backdrop-filter:blur(22px) saturate(160%); background:rgba(26,20,5,.78); }

@supports not ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))) {
  .topbar { background:rgba(12,18,30,.95); }
  .idle-warning { background:#1a1405; }
}
@media (prefers-reduced-transparency:reduce) {
  :root { --g-fill:linear-gradient(180deg, #131c2b, #0d1420); }
  .topbar { background:#101828; -webkit-backdrop-filter:none; backdrop-filter:none; }
  .idle-warning { -webkit-backdrop-filter:none; backdrop-filter:none; background:#1a1405; }
  body::before { opacity:.55; }
}
/* end liquid-glass */
"""

# The two sign-in pages are kept tiny on purpose (the owner is often on a weak link at sea; a test holds each page under a byte budget), so they get this short version of the look:
# the lit ground, the glass card (the whole form sits in one <main>; on the password page an inner .card is made see-through so there is one card, not two), pill buttons and soft fields.
LOGIN_STYLE = r"""
/* liquid-glass */
html{background:#05070c}body{background:transparent;font-family:-apple-system,"SF Pro Text","Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}
body::before{content:"";position:fixed;inset:0;z-index:-1;background:radial-gradient(46vmax 38vmax at 12% 6%,rgba(64,168,255,.46),transparent 68%),radial-gradient(40vmax 34vmax at 92% 10%,rgba(255,138,42,.34),transparent 68%),radial-gradient(52vmax 42vmax at 74% 98%,rgba(112,90,255,.38),transparent 68%)}
main{border:1px solid rgba(255,255,255,.15);border-radius:28px;background:linear-gradient(155deg,rgba(255,255,255,.115),rgba(255,255,255,.04) 40%,rgba(255,255,255,.06)),rgba(12,18,30,.5);box-shadow:0 2px 6px rgba(0,0,0,.3),0 28px 70px rgba(0,0,0,.45),inset 0 1px 0 rgba(255,255,255,.22)}
.card{background:none;border:0;box-shadow:none;margin:0;padding:24px 22px}
input{border-radius:14px;border-color:rgba(255,255,255,.16);background:rgba(0,0,0,.28)}
button{border-radius:999px}.back a{border-radius:999px;border-color:rgba(255,255,255,.15);background:rgba(255,255,255,.06)}
/* end liquid-glass */
"""

# The "service temporarily unavailable" page and the same message as a layer over an open dashboard. His words, 2026-11-23: the page is the dog card (the "not authorised" design: the dog logo and the
# WATCHDOG wordmark centred above the card's text, a gradient bar along its top), and it gets the glass feel on top: the card is see-through with a bright edge, a lit top and two soft shadows (no
# blur: a card never blurs, test_glass.py), and the lights behind it are a little stronger.
UNAVAILABLE_STYLE = r"""
  /* liquid-glass */
  .glow { background:radial-gradient(900px 420px at 50% -80px, rgba(255,154,46,.24), transparent 70%), radial-gradient(700px 380px at 90% 110%, rgba(61,220,151,.16), transparent 70%), radial-gradient(520px 340px at 8% 90%, rgba(64,168,255,.16), transparent 70%); }
  main { border-color:rgba(255,255,255,.16);
    background:linear-gradient(155deg, rgba(255,255,255,.12), rgba(255,255,255,.035) 40%, rgba(255,255,255,.07)), rgba(12,18,30,.72);
    box-shadow:0 2px 6px rgba(0,0,0,.3), 0 30px 80px rgba(0,0,0,.5), inset 0 1px 0 rgba(255,255,255,.24), inset 0 -1px 0 rgba(0,0,0,.28); }
  .button { box-shadow:inset 0 1px 0 rgba(255,255,255,.5), 0 8px 22px rgba(108,200,242,.22); }
  .mail { border-color:rgba(255,255,255,.16); background:rgba(255,255,255,.06); box-shadow:inset 0 1px 0 rgba(255,255,255,.14); }
  .state { box-shadow:inset 0 1px 0 rgba(255,255,255,.18); }
  @media (prefers-reduced-transparency:reduce) { main { background:linear-gradient(180deg, rgba(19,28,43,.96), rgba(10,15,24,.96)); } }
  /* end liquid-glass */
"""

OVERLAY_STYLE = r"""
/* liquid-glass */
#off-screen { background:radial-gradient(900px 420px at 50% -80px, rgba(255,154,46,.24), transparent 70%), radial-gradient(700px 380px at 90% 110%, rgba(61,220,151,.16), transparent 70%), radial-gradient(520px 340px at 8% 90%, rgba(64,168,255,.16), transparent 70%), #05070c; }
#off-screen .card { border-color:rgba(255,255,255,.16);
  background:linear-gradient(155deg, rgba(255,255,255,.12), rgba(255,255,255,.035) 40%, rgba(255,255,255,.07)), rgba(12,18,30,.72);
  box-shadow:0 2px 6px rgba(0,0,0,.3), 0 30px 80px rgba(0,0,0,.5), inset 0 1px 0 rgba(255,255,255,.24), inset 0 -1px 0 rgba(0,0,0,.28); }
#off-screen a.go { box-shadow:inset 0 1px 0 rgba(255,255,255,.5), 0 8px 22px rgba(108,200,242,.22); }
#off-screen a.mail { border-color:rgba(255,255,255,.16); background:rgba(255,255,255,.06); box-shadow:inset 0 1px 0 rgba(255,255,255,.14); }
#off-screen .state { box-shadow:inset 0 1px 0 rgba(255,255,255,.18); }
@media (prefers-reduced-transparency:reduce) { #off-screen .card { background:linear-gradient(180deg, rgba(19,28,43,.96), rgba(10,15,24,.96)); } }
/* end liquid-glass */
"""


# His request, 2026-11-23: "all the icons ... should be made very colourful and really good, bring life into it, relatable, not just static" and "the logo should be the Watchdog, live, colourful",
# and "each playout as its own separate glass row card ... should be kept for other places that have multiple items (the matrix Outputs and Inputs, Encoders)". Three things, all CSS laid over the
# page (no script, no new markup beyond a data-ico word on each card icon): (1) the dog tile in the control page's top bar, (2) a vivid gradient tile with a white glyph for every card icon, each one a
# different colour and each glyph moving a little in its own way (the clock hand turns, the sliders slide, the wrench rocks, the matrix squares pop, the encoder light blinks, the second person bobs,
# the heartbeat beats), and (3) the matrix and encoder tables drawn as a stack of separate glass rows, one card per row. Every movement is inside "no motion preference"; the colours and the cards stay
# for everyone. The tile colours are deep on purpose: a white glyph on each is at least 3:1 (WCAG 2.2 non-text contrast).
LIVELY_STYLE = r"""
/* lively */
/* the top bar's logo is the dog itself (it has its own rounded tile), so the old square frame goes */
.topbar .mark { width:52px; height:52px; padding:0; border:0; border-radius:0; background:none; box-shadow:none; overflow:visible; }
.topbar .mark .dog { width:100%; height:100%; }
.brand .eyebrow { color:#ffb15c; font-weight:700; }
@media (max-width:640px) { .topbar .mark { width:40px; height:40px; } }

/* a header shows its title and nothing under it (his words, 2026-11-23: "no explain or guides, it should always be simple"). The few lines a page's own script still writes there (the matrix's
   headline, the encoders' count, the latency summary) are kept for screen readers only. */
.sub.sr { position:absolute; width:1px; height:1px; margin:-1px; padding:0; overflow:hidden; clip:rect(0 0 0 0); white-space:nowrap; }

/* the card icons: a vivid tile, a white glyph, a soft coloured light underneath */
.ico[data-ico] { --i:37,99,235; position:relative; width:44px; height:44px; color:#ffffff; border:1px solid rgba(var(--i),.9); border-radius:14px;
  background:linear-gradient(150deg, rgba(var(--i),.98), rgba(var(--i),.6)), rgba(8,12,20,.6); box-shadow:inset 0 1px 0 rgba(255,255,255,.45), 0 8px 22px rgba(var(--i),.38); }
.ico[data-ico] svg { width:24px; height:24px; stroke-width:2.2; }
.ico[data-ico="shift"] { --i:219,39,119; }
.ico[data-ico="controls"] { --i:37,99,235; }
.ico[data-ico="maint"] { --i:225,29,72; }
.ico[data-ico="matrix"] { --i:124,58,237; }
.ico[data-ico="encoders"] { --i:234,88,12; }
.ico[data-ico="staff"] { --i:5,150,105; }
.ico[data-ico="reports"] { --i:192,125,4; }
.ico[data-ico="latency"] { --i:8,145,178; }
@media (prefers-reduced-motion:no-preference) {
  .ico[data-ico]::after { content:""; position:absolute; inset:-3px; border-radius:17px; pointer-events:none; box-shadow:0 0 16px 3px rgba(var(--i),.7); opacity:0; animation:icoGlow 3.6s ease-in-out infinite; }
  .ico[data-ico="shift"] svg path { transform-box:view-box; transform-origin:12px 12px; animation:icoSpin 8s linear infinite; }
  .ico[data-ico="controls"] svg circle:nth-of-type(1) { animation:icoSlideA 3.4s ease-in-out infinite; }
  .ico[data-ico="controls"] svg circle:nth-of-type(2) { animation:icoSlideB 3.4s ease-in-out infinite .5s; }
  .ico[data-ico="controls"] svg circle:nth-of-type(3) { animation:icoSlideA 3.4s ease-in-out infinite 1s; }
  .ico[data-ico="maint"] svg { transform-origin:50% 55%; animation:icoRock 2.8s ease-in-out infinite; }
  .ico[data-ico="matrix"] svg rect { transform-box:fill-box; transform-origin:center; animation:icoPop 2.6s ease-in-out infinite; }
  .ico[data-ico="matrix"] svg rect:nth-of-type(2) { animation-delay:.35s; }
  .ico[data-ico="matrix"] svg rect:nth-of-type(4) { animation-delay:.7s; }
  .ico[data-ico="matrix"] svg rect:nth-of-type(3) { animation-delay:1.05s; }
  .ico[data-ico="encoders"] svg circle { animation:icoBlink 1.4s ease-in-out infinite; }
  .ico[data-ico="staff"] svg circle:nth-of-type(2) { animation:icoBob 2.4s ease-in-out infinite; }
  .ico[data-ico="reports"] svg { animation:icoBob 3.2s ease-in-out infinite; }
  .ico[data-ico="latency"] svg path { transform-box:fill-box; transform-origin:center; vector-effect:non-scaling-stroke; animation:icoBeat 1.5s ease-in-out infinite; }
}
@keyframes icoGlow { 0%, 100% { opacity:0; } 50% { opacity:.85; } }
@keyframes icoSpin { to { transform:rotate(360deg); } }
@keyframes icoSlideA { 0%, 100% { transform:translateX(0); } 50% { transform:translateX(-5px); } }
@keyframes icoSlideB { 0%, 100% { transform:translateX(0); } 50% { transform:translateX(5px); } }
@keyframes icoRock { 0%, 100% { transform:rotate(-14deg); } 50% { transform:rotate(14deg); } }
@keyframes icoPop { 0%, 100% { transform:scale(1); opacity:1; } 50% { transform:scale(.72); opacity:.55; } }
@keyframes icoBlink { 0%, 100% { opacity:1; } 50% { opacity:.2; } }
@keyframes icoBob { 0%, 100% { transform:translateY(0); } 50% { transform:translateY(-1.6px); } }
@keyframes icoBeat { 0%, 100% { transform:scaleY(.6); } 50% { transform:scaleY(1.15); } }

/* lists of items: each row is its own glass card (the maintenance list's design, his words: keep it for the matrix Outputs and Inputs and the Encoders) */
.mx-wrap { border:0; border-radius:0; background:none; }                 /* its scrolling and its positioning stay with the base rule (a test needs the box to be position:relative) */
table.mx-table { border-collapse:separate; border-spacing:0 10px; margin-top:-10px; }
table.mx-table thead th { background:none; border:0; padding:8px 14px 0; }
@media (min-width:641px) {
  table.mx-table tbody th, table.mx-table tbody td, table.mx-table tbody tr:last-child th, table.mx-table tbody tr:last-child td {
    padding:13px 14px; vertical-align:middle; border:0; border-top:1px solid var(--g-edge-soft); border-bottom:1px solid var(--g-edge-soft);
    background:linear-gradient(180deg, rgba(255,255,255,.09), rgba(255,255,255,.035)); box-shadow:inset 0 1px 0 rgba(255,255,255,.14); }
  table.mx-table tbody tr > :first-child { border-left:1px solid var(--g-edge-soft); border-radius:16px 0 0 16px; }
  table.mx-table tbody tr > :last-child { border-right:1px solid var(--g-edge-soft); border-radius:0 16px 16px 0; }
  table.mx-table tbody tr > :only-child { border-radius:16px; }
  table.mx-table tbody tr:nth-child(even) { background:none; }
  table.mx-table tbody tr:hover > * { background:linear-gradient(180deg, rgba(255,255,255,.13), rgba(255,255,255,.055)); }
  table.enc-table tr.enc-confirm td { background:rgba(255,77,94,.13); border:1px solid rgba(255,77,94,.6); }
}
@media (max-width:640px) {
  .mx-wrap { overflow:visible; }
  table.mx-table, table.mx-table.enc-table { display:block; min-width:0; border-spacing:0; margin:0; }
  table.mx-table thead { position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0); }
  table.mx-table tbody { display:grid; gap:10px; }
  table.mx-table tbody tr { display:grid; gap:2px; padding:12px 14px; border:1px solid var(--g-edge-soft); border-radius:16px;
    background:linear-gradient(180deg, rgba(255,255,255,.09), rgba(255,255,255,.035)); box-shadow:inset 0 1px 0 rgba(255,255,255,.14); }
  table.mx-table tbody tr:nth-child(even) { background:linear-gradient(180deg, rgba(255,255,255,.09), rgba(255,255,255,.035)); }
  table.mx-table tbody th, table.mx-table tbody td { display:block; padding:3px 0; border:0; background:none; }
  table.mx-table tbody th { font-size:1rem; }
  table.mx-table td::before { display:block; color:var(--muted); font-size:.68rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; }
  #mx-outputs td:nth-of-type(1)::before { content:"Carrying now"; }
  #mx-outputs td:nth-of-type(2)::before { content:"Goes to"; }
  #mx-inputs td:nth-of-type(1)::before { content:"Feeding now"; }
  #enc-rows td:nth-of-type(1)::before { content:"Address"; }
  #enc-rows td:nth-of-type(2)::before { content:"Status"; }
  #enc-rows td:nth-of-type(3)::before { content:"Last restart from here"; }
  #enc-rows td:nth-of-type(4)::before { content:none; }
  #enc-rows tr.enc-confirm td::before { content:none; }
  table.enc-table td:last-child button.enc-btn { width:100%; margin-top:4px; }
  table.enc-table tr.enc-confirm { background:rgba(255,77,94,.13); border-color:rgba(255,77,94,.6); }
}
/* end lively */
"""
