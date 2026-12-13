# File:         test_encoder_dashboard.py
# Purpose:      Tests of the Encoders card on the monitoring dashboard (the unpublished design notes): where it sits (right below the routing setup tiles, above the Zixi Feed
#               card), that it looks like the Site C card (deep orange, folding), that each encoder folds by itself, the small rules its script uses, how it draws a real reading, and that
#               what the encoders say is only ever written as text and never reaches the siren.
# Inputs:       The dashboard page text; the real output of the encoder feed built from the masked real replies; Node for the page script. Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/dashboard.py, encoder_dashboard.py, encoder_feed.py; ops/test_staff_critical.py and ops/test_staff_pages.py (page helpers), ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_dashboard.py"""
import importlib
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

feed = importlib.import_module("app.encoder_feed")
dashboard = importlib.import_module("app.dashboard")
encoders = fx.encoders
PAGE = tsc.DASH_PAGE
BEGIN, END = "// ==== Encoders card (begin)", "// ==== Encoders card (end)"


def card_script():
    return PAGE[PAGE.index(BEGIN):PAGE.index(END)]


def snapshot(edit=None, poll_twice=False):
    class Link:
        def fetch(self, ip, user, password):
            key = next(item.key for item in encoders.ENCODERS if item.ip == ip)
            return feed.FetchResult("ok", fx.status_xml(key))
    clock = [100.0]
    f = feed.Feed(encoders.ENCODERS, encoders.Settings("admin", "x"), Link(), monotonic=lambda: clock[0])
    f.poll_once()
    if poll_twice:
        clock[0] += 5
        f.poll_once()
    snap = f.snapshot()
    if edit:
        edit(snap)
    return json.loads(json.dumps(snap))


# ---- 1. Where it is and how it looks -----------------------------------------------------------------------------------------------------------------
class PlaceAndLookTests(unittest.TestCase):
    def test_it_sits_right_below_the_routing_setup_tiles_and_above_the_site_c_card(self):
        self.assertLess(PAGE.index('id="matrix-tiles"'), PAGE.index('id="enc-panel"'))
        self.assertLess(PAGE.index('id="enc-panel"'), PAGE.index('id="vz-panel"'))
        between = PAGE[PAGE.index('id="matrix-tiles"'):PAGE.index('<details id="enc-panel"')]
        self.assertNotIn("<details", between)                                              # nothing else is squeezed in between

    def test_it_is_the_same_deep_orange_folding_card_as_the_site_c_one_and_starts_folded_and_hidden(self):
        tag = re.search(r'<details id="enc-panel"[^>]*>', PAGE).group(0)
        self.assertRegex(tag, r'class="vz enc vz-nodata"')
        self.assertIn(" hidden", tag)
        self.assertNotRegex(tag, r"\sopen[\s>]")
        card = PAGE[PAGE.index('id="enc-panel"'):PAGE.index('id="vz-panel"')]
        self.assertIn('<summary class="vz-summary">', card)
        self.assertIn('id="enc-headline"', card)
        self.assertIn('id="enc-body"', card)
        self.assertEqual(re.findall(r"\.enc\s*>\s*\.vz-summary\s*\{[^}]*background", PAGE), [])           # it adds no colour of its own to the header: the Site C card's own orange shows

    def test_each_encoder_folds_by_itself_with_a_dot_a_word_and_one_line(self):
        for needle in (".enc-item", ".enc-row", ".enc-dot", ".enc-word", ".enc-line", ".enc-detail"):
            self.assertIn(needle, PAGE)

    def test_on_a_phone_nothing_can_push_the_page_sideways_and_the_body_gets_tighter_padding(self):
        css = PAGE[PAGE.index(".enc-item"):]
        self.assertIn("overflow-wrap:anywhere", css)
        self.assertRegex(PAGE, r"@media \(max-width:\d+px\)[^{]*\{[^}]*\.enc-body \{ padding:")
        self.assertIn("min-width:0", css)

    def test_the_header_says_only_the_name_like_the_site_c_card_and_keeps_the_summary_words_for_screen_readers(self):
        # His words (2026-11-17, with a screenshot): "The encoders should not carry anything below all those writing". The words "4 of 4 online, 5 of 8 pushes connected" under
        # the name made this header taller than the Site C one. They stay in the page, visually hidden and announced, exactly as the Site C header's own are.
        css = PAGE[PAGE.index("/* encoders-card */"):PAGE.index("/* end encoders-card */")]
        self.assertRegex(css, r"\.enc-headline \{ position:absolute; width:1px; height:1px;[^}]*clip:rect\(0 0 0 0\)")
        self.assertNotRegex(css, r"\.enc-headline \{[^}]*text-align")                       # no visible placement left for it, on a desktop or a phone
        self.assertNotRegex(css, r"@media[^{]*\{[^}]*\.enc-headline")
        self.assertNotRegex(css, r"\.enc \.vz-summary \{ flex-wrap")                         # the header is one row again, never two
        card = PAGE[PAGE.index('id="enc-panel"'):PAGE.index('id="vz-panel"')]
        self.assertIn('<span class="eyebrow">Encoders</span><span id="enc-headline" class="enc-headline" role="status">', card)

    def test_the_name_in_both_orange_headers_is_centred_between_the_dot_and_the_chevron(self):
        # His words: "the text for Encoder and Site C zixi feed should be centered". One rule serves both headers, so the two cannot drift apart.
        rule = re.search(r"\.vz-summary \.eyebrow \{([^}]*)\}", PAGE).group(1)
        self.assertRegex(rule, r"flex:\s*1 1 auto")                                          # it takes the room between the dot and the chevron ...
        self.assertRegex(rule, r"text-align:\s*center")                                      # ... and sits in the middle of it
        self.assertIn('<span class="eyebrow">Zixi Feed</span>', PAGE)
        self.assertIn('<span class="eyebrow">Encoders</span>', PAGE)
        self.assertRegex(PAGE, r"\.vz-summary::after \{[^}]*margin-left:auto")               # the chevron still stays at the right edge

    def test_it_is_in_the_page_that_has_the_topology_view_too_because_both_come_from_one_template(self):
        self.assertIn('id="enc-panel"', dashboard.render_topology_html("view-token-for-tests"))

    def test_the_siren_and_the_banner_do_not_listen_to_it(self):
        line = next(item for item in PAGE.splitlines() if "uiState.criticalActive = " in item)
        self.assertNotIn("enc", line.lower())
        self.assertNotIn("encoders", tsp.function_body(PAGE, "renderBanner"))
        self.assertNotIn("setAlarm", card_script())

    def test_it_is_drawn_from_every_frame(self):
        self.assertRegex(tsp.function_body(PAGE, "renderAll"), r"renderEncoders\(uiState\.lastData\.encoders\)")

    def test_the_script_writes_text_only(self):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(forbidden, card_script(), forbidden)


# ---- 2. The small rules, run in Node ----------------------------------------------------------------------------------------------------------------
def pure(name, expression):
    return tsc.node_eval(tsp.function_body(PAGE, name), [expression])[0]


class RuleTests(unittest.TestCase):
    def test_bitrates_are_written_the_way_the_site_c_card_writes_them(self):
        for kbps, text in ((None, "not reported"), (0, "0 kbit/s"), (950, "950 kbit/s"), (1226, "1.23 Mbit/s"), (5000, "5.00 Mbit/s")):
            self.assertEqual(pure("encKbps", f"encKbps({json.dumps(kbps)})"), text, kbps)

    def test_the_bar_is_the_actual_bitrate_as_a_percent_of_the_target_and_never_wider_than_the_card(self):
        for actual, target, want in ((1226, 5000, 25), (5000, 5000, 100), (6000, 5000, 120), (9000, 5000, 130), (0, 5000, 0), (None, 5000, None), (100, 0, None), (100, None, None)):
            self.assertEqual(pure("encTargetPercent", f"encTargetPercent({json.dumps(actual)}, {json.dumps(target)})"), want, (actual, target))

    def test_the_small_line_is_drawn_from_the_recent_numbers_and_needs_at_least_two(self):
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([], 100, 20, 0)"), "")
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([5], 100, 20, 0)"), "")
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([0, 10], 100, 20, 0)"), "0.0,20.0 100.0,0.0")
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([5, 5], 100, 20, 100)"), "0.0,19.0 100.0,19.0")       # a fixed top (percent) keeps a flat line low, not at the ceiling
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([5, 5], 100, 20, 0)"), "0.0,10.0 100.0,10.0")         # no fixed top: a flat line sits mid-height
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([3700, 3800, 3750], 100, 20, 0)"), "0.0,11.3 50.0,8.7 100.0,10.0")      # a bitrate is scaled to its own range but never to less than a fifth of its value, so a wobble of a percent stays a wobble
        self.assertEqual(pure("encSparkPoints", "encSparkPoints([1000, 3000], 100, 20, 0)"), "0.0,20.0 100.0,0.0")          # a real change fills the height

    def test_the_history_keeps_sixty_points_and_skips_a_reading_the_page_already_has(self):
        code = tsp.function_body(PAGE, "encHistoryAdd")
        out = tsc.node_eval(code, ["(function () { var s = {}; var a = encHistoryAdd(s, 'site_c:cpu', 3, 5, 60), b = encHistoryAdd(s, 'site_c:cpu', 3, 5, 60), c = encHistoryAdd(s, 'site_c:cpu', 4, 6, 60);"
                                   " for (var i = 5; i < 80; i++) { encHistoryAdd(s, 'site_c:cpu', i, i, 60); } return [a, b, c, s['site_c:cpu'].values.length, s['site_c:cpu'].values[59]]; })()"])[0]
        self.assertEqual(out, [True, False, True, 60, 79])

    def test_a_multicast_group_is_matched_to_what_the_studio_pcs_hear_of_it(self):
        group = tsp.function_body(PAGE, "encGroup") + "\n" + tsp.function_body(PAGE, "encArrival")
        block = {"streams": [{"address": "udp://@224.1.1.1:5004", "mbit_per_s": 3.84, "word": "OK", "level": "ok"}, {"address": "udp://@224.1.1.1:5005", "mbit_per_s": 0, "word": "NO DATA", "level": "critical"}]}
        calls = [f"encArrival('224.1.1.1:5004', {json.dumps(block)})", f"encArrival('224.1.1.1:5005', {json.dumps(block)})", f"encArrival('224.1.1.1:5999', {json.dumps(block)})", "encArrival('224.1.1.1:5004', null)",
                 "encGroup('udp://@224.1.1.1:5004')", "encGroup('224.1.1.1:5004')"]
        out = tsc.node_eval(group, calls)
        self.assertEqual(out[0], "Arriving at the studio PCs: 3.8 Mbit/s, OK")
        self.assertEqual(out[1], "Arriving at the studio PCs: 0.0 Mbit/s, NO DATA")
        self.assertEqual(out[2], "No report from the studio PCs for this group")
        self.assertEqual(out[3], "No report from the studio PCs for this group")
        self.assertEqual(out[4:], ["224.1.1.1:5004", "224.1.1.1:5004"])

    def test_a_chart_top_is_rounded_up_to_a_plain_number_with_a_little_head_room(self):
        for value, want in ((1226, 2000), (8040, 10000), (4000, 5000), (2200, 2500), (100, 200), (0, 1), (None, 1)):
            self.assertEqual(pure("encNiceTop", f"encNiceTop({json.dumps(value)})"), want, value)

    def test_the_grid_labels_of_a_chart_have_no_trailing_zeros(self):
        for kbps, text in ((None, ""), (500, "500 kbit/s"), (750.4, "750 kbit/s"), (1000, "1 Mbit/s"), (2500, "2.5 Mbit/s"), (10000, "10 Mbit/s"), (17500, "17.5 Mbit/s")):
            self.assertEqual(pure("encKbpsShort", f"encKbpsShort({json.dumps(kbps)})"), text, kbps)

    def test_the_area_and_the_line_follow_the_numbers_and_never_leave_their_box(self):
        self.assertEqual(pure("encAreaPath", "encAreaPath([0, 10], 100, 20, 10)"), "M0,20 L0.0,20.0 L100.0,0.0 L100,20 Z")
        self.assertEqual(pure("encAreaPath", "encAreaPath([5], 100, 20, 10)"), "")
        self.assertEqual(pure("encAreaPath", "encAreaPath([5, 50], 100, 20, 0)"), "")
        self.assertEqual(pure("encTracePoints", "encTracePoints([0, 10], 100, 20, 10)"), "0.0,20.0 100.0,0.0")
        self.assertEqual(pure("encTracePoints", "encTracePoints([5, 50, -3], 100, 20, 10)"), "0.0,10.0 50.0,0.0 100.0,20.0")        # above the top stays at the top, below zero at the bottom

    def test_how_far_back_a_chart_reaches_is_said_in_words_and_short(self):
        for ms, words, short in ((1000, "1 second", "1 s ago"), (40000, "40 seconds", "40 s ago"), (89000, "89 seconds", "89 s ago"), (90000, "2 minutes", "2 min ago"), (300000, "5 minutes", "5 min ago")):
            self.assertEqual(pure("encSpanWords", f"encSpanWords({ms})"), words, ms)
            self.assertEqual(pure("encSpanShort", f"encSpanShort({ms})"), short, ms)

    def test_the_verdict_word_follows_the_state_first_and_then_the_level(self):
        for card, want in (({"state": "no_answer"}, ["No answer", "critical"]), ({"state": "login_refused"}, ["Login refused", "warning"]), ({"state": "unknown"}, ["No report", "nodata"]),
                           ({"state": "online", "level": "ok"}, ["Healthy", "ok"]), ({"state": "online", "level": "warning"}, ["Attention", "warning"]), ({"state": "online", "level": "critical"}, ["Critical", "critical"]),
                           ({"state": "online"}, ["No data", "nodata"])):
            out = eval_card([f"(function () {{ var v = encVerdict({json.dumps(card)}); return [v.word, v.level]; }})()"])[0]
            self.assertEqual(out, want, card)

    def test_a_healthy_encoder_has_no_reasons_and_an_unwell_one_says_why_in_plain_words(self):
        reasons = lambda card: eval_card([f"encReasons({json.dumps(card)}).map(function (r) {{ return r.level + ': ' + r.text; }})"])[0]
        self.assertEqual(reasons({"state": "online", "level": "ok", "problems": []}), [])
        self.assertEqual(reasons({"state": "online", "level": "warning", "problems": ["Twitch push not connected"]}), ["warning: Twitch push not connected"])
        self.assertEqual(reasons({"state": "no_answer", "stale": True, "age_s": 42}), ["critical: The encoder did not answer the last readings", "warning: Last numbers are 42 s old"])
        self.assertEqual(reasons({"state": "unknown"}), ["nodata: No studio PC has sent a reading of this encoder yet"])

    def test_the_four_figures_come_from_what_each_unit_really_reports(self):
        cards = {card["key"]: card for card in snapshot()["encoders"]}
        figures = lambda key: eval_card([f"encKpis({json.dumps(cards[key])}).map(function (k) {{ return [k.label, k.value, k.sub]; }})"])[0]
        self.assertEqual(figures("site_c"), [["Bitrate", "8.04 Mbit/s", "of 17.50 Mbit/s target"], ["Resolution", "1920x1080", ""], ["Frame rate", "30 fps", "4 of 4 inputs locked"], ["Codec", "H.264 / H.265", "Audio 48 kHz"]])
        small = figures("usa_roku")
        self.assertEqual(small[0], ["Bitrate (target)", "7.80 Mbit/s", ""])                  # no actual bitrate: the label says target; no sentence explains it (his words, 2026-11-18)
        self.assertEqual(small[1], ["Resolution", "1920x1080", "and 640x360"])
        self.assertEqual(small[3], ["Codec", "H.264", "Audio 48 kHz"])

    def test_the_chart_shows_the_bitrate_when_the_unit_reports_it_and_the_cpu_when_it_does_not(self):
        cards = {card["key"]: card for card in snapshot()["encoders"]}
        spec = lambda key: eval_card([f"(function () {{ var s = encChartSpec({json.dumps(cards[key])}, {{}}); return s ? [s.id, s.name, s.top, s.topLabel, s.midLabel] : null; }})()"])[0]
        self.assertEqual(spec("site_c"), ["site_c:total", "Bitrate", 10000, "10 Mbit/s", "5 Mbit/s"])
        self.assertEqual(spec("usa_roku"), ["usa_roku:cpu", "CPU", 100, "100%", "50%"])
        self.assertIsNone(eval_card(["encChartSpec({key: 'x', streams: [], device: {}}, {})"])[0])

    def test_the_numbers_behind_the_chart_keep_only_the_last_five_minutes(self):
        out = eval_card(["(function () { var s = {}; encHistoryAdd(s, 'a', 1, 1, 60, 0); encHistoryAdd(s, 'a', 2, 2, 60, 100000); encHistoryAdd(s, 'a', 3, 3, 60, 310000); return s.a.values; })()"])[0]
        self.assertEqual(out, [2, 3])                                                      # the first is 310 seconds old and goes; the one 210 seconds old stays

    def test_how_old_a_reading_is_is_said_in_words(self):
        for seconds, text in ((0, "just read"), (1, "just read"), (7, "7 s ago"), (130, "2 min ago"), (None, "never read")):
            self.assertEqual(pure("encAge", f"encAge({json.dumps(seconds)})"), text, seconds)


# ---- 3. Drawing a real reading, in Node -------------------------------------------------------------------------------------------------------------
PRELUDE = r"""
var __made = [];
function __El(tag) { this.tag = tag; this.children = []; this.className = ""; this._text = ""; this.attrs = {}; this.hidden = false; this.open = false; this.style = {}; this.listeners = {}; __made.push(tag); }
__El.prototype.appendChild = function (c) { this.children.push(c); return c; };
__El.prototype.setAttribute = function (n, v) { this.attrs[n] = String(v); };
__El.prototype.addEventListener = function (n, f) { this.listeners[n] = f; };
Object.defineProperty(__El.prototype, "textContent", {get: function () { return this._text; }, set: function (v) { this._text = String(v); this.children = []; }});
var __els = {};
var document = {getElementById: function (id) { return __els[id] || (__els[id] = new __El("#" + id)); }, createElement: function (t) { return new __El(t); }, createElementNS: function (ns, t) { return new __El(t); }};
var uiState = {lastData: null};
function __text(n) { return [n._text].concat(n.children.map(__text)).join(" ").split(" ").filter(Boolean).join(" "); }
function __find(n, test, out) { out = out || []; if (test(n)) { out.push(n); } n.children.forEach(function (c) { __find(c, test, out); }); return out; }
"""


def eval_card(calls):
    code = PRELUDE + tsp.function_body(PAGE, "vzEl") + "\n" + tsp.function_body(PAGE, "uiNoun") + "\n" + tsp.function_body(PAGE, "uiPlural") + "\n" + card_script()
    return tsc.node_eval(code, calls)


def draw(block, site_c=None):
    return f"(function () {{ uiState.lastData = {{site_c_feed: {json.dumps(site_c)}}}; renderEncoders({json.dumps(block)}); return 0; }})()"


class DrawingTests(unittest.TestCase):
    def test_no_block_hides_the_card_so_the_standby_and_an_older_listener_show_nothing(self):
        out = eval_card([draw(None), "document.getElementById('enc-panel').hidden"])
        self.assertTrue(out[1])

    def test_a_real_reading_shows_the_card_with_its_one_line_and_the_four_encoders_in_his_order(self):
        block = snapshot()
        out = eval_card([draw(block), "[document.getElementById('enc-panel').hidden, document.getElementById('enc-panel').className, document.getElementById('enc-headline').textContent]",
                         "document.getElementById('enc-body').children.map(function (item) { return item.children[0].children.map(function (c) { return c.textContent; }); })"])
        self.assertEqual(out[1], [False, "vz vz-warning enc", "4 of 4 online, 5 of 8 pushes connected"])
        rows = out[2]
        self.assertEqual([row[1] for row in rows], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder"])
        self.assertEqual([row[2] for row in rows], ["ONLINE"] * 4)
        self.assertEqual(rows[0][3], "CPU 5%, 55 C, 4 of 4 inputs locked, 1 of 2 pushes connected")

    def test_the_card_goes_red_in_its_dot_only_when_an_encoder_does_not_answer_and_never_takes_the_site_c_cards_critical_look(self):
        def down(snap):
            snap["encoders"][1].update(state="no_answer", word="NO ANSWER", level="critical", headline="No answer")
            snap["level"] = "critical"
        out = eval_card([draw(snapshot(down)), "document.getElementById('enc-panel').className", draw(snapshot(lambda s: s.update(level="nodata"))), "document.getElementById('enc-panel').className"])
        self.assertEqual(out[1], "vz enc enc-bad")
        self.assertEqual(out[3], "vz vz-nodata enc")

    def test_each_encoder_is_closed_until_opened_and_stays_as_the_person_left_it_through_the_next_frame(self):
        block = snapshot()
        out = eval_card([draw(block), "document.getElementById('enc-body').children.map(function (i) { return i.open; })",
                         "(function () { var item = document.getElementById('enc-body').children[2]; item.open = true; item.listeners.toggle({}); return 0; })()", draw(snapshot(poll_twice=True)),
                         "document.getElementById('enc-body').children.map(function (i) { return i.open; })"])
        self.assertEqual(out[1], [False] * 4)
        self.assertEqual(out[4], [False, False, True, False])

    def test_the_site_c_encoder_opens_to_now_inputs_streams_and_the_zixi_feed_beside_what_the_studio_pcs_hear(self):
        site_c = {"streams": [{"address": "udp://@224.1.1.1:5004", "mbit_per_s": 1.2, "word": "OK", "level": "ok"}, {"address": "udp://@224.1.1.1:5005", "mbit_per_s": 1.1, "word": "OK", "level": "ok"}]}
        out = eval_card([draw(snapshot(), site_c), "__text(document.getElementById('enc-body').children[0].children[1])"])[1]
        for text in ("CPU", "Temperature", "Memory", "Uptime", "Input 1", "1920x1080i", "locked", "Input 1 main", "H.264", "1.23 Mbit/s", "Castr", "us-east.castr.io", "connected", "SRT caller", "not connected",
                     "Zixi multicast feed", "224.1.1.1:5004", "Input 2 main", "Arriving at the studio PCs: 1.2 Mbit/s, OK", "UDP packets", "11 streams", "Hi3531DV200 INPUTx4", "2.10"):
            self.assertIn(text, out, text)

    def test_a_small_unit_labels_its_target_and_shows_the_send_backlog_without_the_sentence_he_removed(self):
        out = eval_card([draw(snapshot()), "__text(document.getElementById('enc-body').children[1].children[1])"])[1]
        for text in ("Twitch", "cdg.contribute.live-video.net", "not connected", "Send backlog 445 KB, 172 frames", "Target 7.00 Mbit/s"):
            self.assertIn(text, out, text)
        self.assertNotIn("does not report the live rate", out)                               # his words (2026-11-18): "you dont need to include this statement"
        self.assertNotIn("does not report the live rate", card_script())
        self.assertNotIn("Actual bitrate is not reported", out)                              # said once, in the Bitrate figure, not again under every stream
        self.assertNotIn("Zixi", out)

    def test_an_encoder_that_does_not_answer_says_so_and_marks_the_old_numbers_as_old(self):
        def down(snap):
            snap["encoders"][1].update(state="no_answer", word="NO ANSWER", level="critical", headline="No answer", stale=True, age_s=42)
        out = eval_card([draw(snapshot(down)), "__text(document.getElementById('enc-body').children[1])"])[1]
        self.assertIn("NO ANSWER", out)
        self.assertIn("Last numbers are 42 s old", out)

    def test_the_cpu_and_stream_lines_grow_with_each_new_reading_and_not_with_a_repeat(self):
        out = eval_card([draw(snapshot()), draw(snapshot()), draw(snapshot(poll_twice=True)), "[encHistory['site_c:cpu'].values.length, Object.keys(encHistory).filter(function (k) { return k.indexOf('site_c:') === 0; }).length > 1]"])[3]
        self.assertEqual(out, [2, True])

    def test_text_from_an_encoder_is_only_ever_text_never_an_element(self):
        hostile = "<img src=x onerror=alert(1)>"

        def edit(snap):
            snap["encoders"][0]["title"] = hostile
            snap["encoders"][0]["streams"][0]["outputs"][0]["where"] = hostile
            snap["encoders"][0]["problems"] = [hostile]
        out = eval_card([draw(snapshot(edit)), "__text(document.getElementById('enc-body'))", "__made.filter(function (t) { return t === 'img' || t === 'script' || t === 'iframe'; }).length"])
        self.assertIn(hostile, out[1])
        self.assertEqual(out[2], 0)

    def test_there_is_no_messages_section_and_a_healthy_encoder_shows_only_its_verdict(self):
        # His words (2026-11-18): the stream-health panel was only a style reference, "we do not need a chat section or messages". A healthy encoder is just "Healthy"; no filler line.
        healthy = snapshot()["encoders"][3]
        self.assertEqual((healthy["level"], healthy["problems"]), ("ok", []))
        out = eval_card([draw(snapshot()), "__text(document.getElementById('enc-body').children[3].children[1])",
                         "__find(document.getElementById('enc-body'), function (n) { return /^enc-(messages|msg)/.test(n.className); }).length",
                         "__find(document.getElementById('enc-body').children[3], function (n) { return n.className === 'enc-reasons'; }).length"])
        self.assertIn("Healthy", out[1])
        self.assertNotIn("No issues detected", out[1])
        self.assertNotIn("Messages", out[1])
        self.assertEqual(out[2], 0)
        self.assertEqual(out[3], 0)
        self.assertNotIn("Messages", card_script())
        self.assertNotIn("No issues detected", card_script())

    def test_an_encoder_that_is_not_healthy_says_why_in_a_short_list_under_its_verdict(self):
        out = eval_card([draw(snapshot()),
                         "__text(__find(document.getElementById('enc-body').children[1], function (n) { return /^enc-health /.test(n.className); })[0])",
                         "__find(document.getElementById('enc-body').children[1], function (n) { return n.className === 'enc-reasons'; })[0].children.map(function (li) { return li.textContent; })"])
        self.assertIn("Attention", out[1])
        self.assertIn("USA stream to Castr (Roku)", out[1])                                  # what it carries, under the verdict
        self.assertEqual(out[2], ["Twitch push not connected"])

    def test_each_open_encoder_has_exactly_two_folds_in_his_order_device_and_input_then_stream_status(self):
        # His words (2026-11-18): "each encoder is suppose to have 2 collaspeable panel the first will be device and input ... the second ... stream status".
        out = eval_card([draw(snapshot(poll_twice=True)), "document.getElementById('enc-body').children.map(function (item) { return item.children[1].children.map(function (c) { return [c.tag, c.className, c.children[0].children[0].textContent]; }); })"])[1]
        for folds in out:
            self.assertEqual(folds, [["details", "enc-more enc-fold-dev", "Device and input"], ["details", "enc-more enc-fold-stat", "Stream status"]])

    def test_stream_status_reads_from_the_top_verdict_figures_chart_outputs_and_zixi_and_device_and_input_holds_the_device_then_the_inputs(self):
        out = eval_card([draw(snapshot(poll_twice=True)), "document.getElementById('enc-body').children[0].children[1].children.map(function (fold) { return fold.children[1].children.map(function (c) { return c.className; }); })"])[1]
        self.assertEqual([name.split(" ")[0] for name in out[1]], ["enc-health", "enc-kpis", "enc-chart", "enc-section", "enc-section"])      # verdict, figures, chart, outputs, zixi
        sections = eval_card([draw(snapshot(poll_twice=True)), "__find(document.getElementById('enc-body').children[0].children[1].children[0], function (n) { return n.className === 'enc-title'; }).map(function (n) { return n.textContent; })"])[1]
        self.assertEqual(sections, ["Device", "Inputs"])                                     # the device's parameters first, the inputs after them

    def test_the_chart_is_the_bitrate_for_site_c_and_the_cpu_for_a_unit_with_no_bitrate_and_waits_for_a_second_reading(self):
        titles = "__find(document.getElementById('enc-body'), function (n) { return n.className === 'enc-chart-title'; }).map(function (n) { return n.textContent; })"
        out = eval_card([draw(snapshot()), titles, "__text(__find(document.getElementById('enc-body').children[0], function (n) { return n.className === 'enc-chart'; })[0])",
                         draw(snapshot(poll_twice=True)), titles])
        self.assertEqual([title.split(",")[0] for title in out[1]], ["Bitrate", "CPU", "CPU", "CPU"])
        self.assertIn("Collecting readings", out[2])                                         # one reading is not a line: it says so instead of drawing an empty box
        self.assertTrue(all(", last " in title for title in out[4]))                         # with a second reading there is a line and the title says how far back it reaches

    def test_stream_status_starts_open_and_device_and_input_closed_and_each_stays_as_the_person_left_it_through_the_next_frame(self):
        fold = lambda part: f"__find(document.getElementById('enc-body').children[0], function (n) {{ return n.className === 'enc-more enc-fold-{part}'; }})[0]"
        out = eval_card([draw(snapshot()), f"[{fold('dev')}.open, {fold('stat')}.open]",
                         f"(function () {{ var d = {fold('dev')}, s = {fold('stat')}; d.open = true; d.listeners.toggle({{}}); s.open = false; s.listeners.toggle({{}}); return 0; }})()",
                         draw(snapshot(poll_twice=True)), f"[{fold('dev')}.open, {fold('stat')}.open]"])
        self.assertEqual([out[1], out[4]], [[False, True], [True, False]])

    def test_a_closed_fold_still_says_the_state_so_an_alarm_shows_without_opening_anything(self):
        def unwell(snap):
            snap["encoders"][1].update(level="warning")
        bars = "__find(document.getElementById('enc-body').children[1], function (n) { return /^enc-fold-line /.test(n.className); }).map(function (n) { return [n.className, n.textContent]; })"
        out = eval_card([draw(snapshot(unwell)), bars])[1]
        self.assertEqual(out[0], ["enc-fold-line enc-lv-nodata", "CPU 14%"])
        self.assertEqual(out[1], ["enc-fold-line enc-lv-warning", "Attention, 7.80 Mbit/s target, 1 of 2 pushes connected"])

    def test_a_block_missing_parts_is_drawn_without_an_error(self):
        thin = {"configured": True, "level": "ok", "summary": "x", "encoders": [{"key": "a", "title": "A", "state": "online", "word": "ONLINE", "level": "ok", "headline": "h"}]}
        out = eval_card([draw(thin), "__text(document.getElementById('enc-body'))"])
        self.assertIn("A", out[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
