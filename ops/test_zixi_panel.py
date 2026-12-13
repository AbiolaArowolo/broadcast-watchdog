# File:         test_zixi_panel.py
# Purpose:      Tests of the Zixi Feed card on the monitoring dashboard (the unpublished design notes): where it sits and what it holds (the Zixi's two folds in the owner's order, then the studio PCs'
#               multicast tiles in a closed third fold), the small rules its script uses, how it draws a real reading and each way the reading can be missing, and that what the device says is
#               only ever written as text, with no address in the page's own text.
# Inputs:       The dashboard page text; the real output of the Zixi reader built from the made-up replies (ops/zixi_fixtures.py) and of site_c_feed.snapshot; Node for the page script.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/dashboard.py, zixi_dashboard.py, zixi_feed.py, site_c_feed.py; ops/test_encoder_dashboard.py (the page harness), ops/test_site_c_feed_logic.py, ops/zixi_fixtures.py.
"""Run: python ops/test_zixi_panel.py"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_encoder_dashboard as ted  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402
import test_site_c_feed_logic as tvl  # noqa: E402
import zixi_fixtures as fx  # noqa: E402

zf, vf = fx.zixi_feed, fx.zixi_feed.site_c_feed
PAGE = tsc.DASH_PAGE
BEGIN, END = "// ==== Zixi Feed card (begin)", "// ==== Zixi Feed card (end)"
ENV = {"WATCHDOG_ZIXI_USER": "admin", "WATCHDOG_ZIXI_PASSWORD": "pw-not-real"}
HOSTILE = "<img src=x onerror=alert(1)>"


def zixi_script():
    return PAGE[PAGE.index(BEGIN):PAGE.index(END)]


def eval_zixi(calls):
    code = ted.PRELUDE + "\n".join(tsp.function_body(PAGE, name) for name in ("vzEl", "uiNoun", "uiPlural")) + "\n" + ted.card_script() + "\n" + zixi_script()
    return tsc.node_eval(code, calls)


def pure(expression):
    return eval_zixi([expression])[0]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def block(edit_link=None, fault_seconds=0, edit_block=None, polls=2):
    """The `site_c_feed` block of a live frame, built by the real code: the Site C snapshot of an empty database with the Zixi reader as its basis, and the Zixi block beside it."""
    clock, link = Clock(), fx.FakeLink()
    if edit_link:
        edit_link(link)
    feed = zf.Feed(zf.settings_from_environ(ENV)[0], link, monotonic=clock)
    for _ in range(polls):
        feed.poll_once()
        clock.t += 5
    for _ in range(int(fault_seconds / 5)):
        feed.poll_once()
        clock.t += 5
    conn = tvl.database()
    snap = vf.snapshot(conn, tvl.at(0), tvl.S, feed)
    snap["zixi"] = feed.snapshot()
    snap = json.loads(json.dumps(snap, allow_nan=False))
    if edit_block:
        edit_block(snap)
    return snap


def draw(snap):
    return f"(function () {{ renderZixi({json.dumps(snap)}); return 0; }})()"


def fold(part):
    return f"__find(document.getElementById('zx-body'), function (n) {{ return n.className === 'enc-more enc-fold-{part}'; }})[0]"


TEXT = "__text(document.getElementById('zx-body'))"


# ---- 1. Where it is and what it holds ------------------------------------------------------------------------------------------------------------------
class PlaceTests(unittest.TestCase):
    def test_the_card_holds_the_zixi_area_first_and_the_closed_multicast_fold_after_it_and_keeps_the_old_markup(self):
        card = PAGE[PAGE.index('<details id="vz-panel"'):PAGE.index('<main id="dashboard-view">')]
        self.assertLess(card.index('id="zx-body"'), card.index('id="vz-pc"'))
        self.assertLess(card.index('id="vz-pc"'), card.index('id="vz-tools"'))
        self.assertLess(card.index('id="vz-tools"'), card.index('id="vz-body"'))
        self.assertRegex(card, r'<div id="vz-tools" class="vz-tools"></div>')
        tag = re.search(r'<details id="vz-pc"[^>]*>', card).group(0)
        self.assertNotRegex(tag, r"\sopen[\s>]")                                                  # closed until opened
        self.assertIn("Multicast heard at the studio PCs", card)
        self.assertIn('<span class="eyebrow">Zixi Feed</span>', card)

    def test_it_sits_in_the_same_page_order_as_before_below_the_encoders_and_above_the_playouts(self):
        self.assertLess(PAGE.index('id="enc-panel"'), PAGE.index('id="vz-panel"'))
        self.assertLess(PAGE.index('id="vz-panel"'), PAGE.index('id="dashboard-view"'))

    def test_the_card_draws_the_zixi_area_whenever_it_draws_the_tiles(self):
        self.assertIn("renderZixi(block);", tsp.function_body(PAGE, "renderSiteC"))
        self.assertIn("var pc = s.multicast || s;", tsp.function_body(PAGE, "renderSiteC"))          # a tile shows what the PCs say; the card's level is what decides the alarm

    def test_the_script_writes_text_only_and_names_no_address_of_any_device(self):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "createTextNode"):
            self.assertNotIn(forbidden, zixi_script(), forbidden)
        for forbidden in ("udp://", "224.1.1.1", "192.168.", "203.0.113"):
            self.assertNotIn(forbidden, zixi_script() + PAGE[PAGE.index("/* zixi-card */"):PAGE.index("/* end zixi-card */")], forbidden)

    def test_the_styles_use_the_card_tokens_and_nothing_hard_coded_and_a_phone_gets_tighter_padding(self):
        css = PAGE[PAGE.index("/* zixi-card */"):PAGE.index("/* end zixi-card */")]
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,6}\b")
        self.assertRegex(css, r"@media \(max-width:\d+px\)[^{]*\{[^}]*\.zx-body \{ padding:")
        self.assertIn("var(--feed-ink)", css)

    def test_the_siren_and_the_banner_are_not_changed_by_the_zixi_script(self):
        self.assertNotIn("setAlarm", zixi_script())
        self.assertNotIn("renderBanner", zixi_script())


# ---- 2. The small rules, in Node -----------------------------------------------------------------------------------------------------------------------
class RuleTests(unittest.TestCase):
    def test_the_verdict_follows_the_state_first_and_then_the_worst_stream(self):
        def verdict(z, **extra):
            out = pure(f"(function () {{ var v = zxVerdict({json.dumps({'zixi': z, **extra})}); return [v.word, v.level, v.reasons.map(function (r) {{ return r.level + ': ' + r.text; }})]; }})()")
            return out
        streams = lambda *levels: [{"stream": s, "label": "Main stream" if s == "5005" else "Backup stream", "level": level, "cause": "" if level == "ok" else "Zixi input has no signal for 50 s"} for s, level in zip(("5005", "5004"), levels)]
        self.assertEqual(verdict(None)[:2], ["Not read directly", "nodata"])
        self.assertEqual(verdict({"state": "online", "via": "core-lost", "streams": []})[:2], ["Unknown", "nodata"])
        self.assertEqual(verdict({"state": "waiting", "streams": []})[:2], ["Waiting", "nodata"])
        self.assertEqual(verdict({"state": "login_refused", "streams": []})[:2], ["Login refused", "warning"])
        self.assertEqual(verdict({"state": "online", "streams": streams("ok", "ok")}), ["Healthy", "ok", []])
        self.assertEqual(verdict({"state": "online", "streams": streams("ok", "warning")})[:2], ["Attention", "warning"])
        self.assertEqual(verdict({"state": "online", "streams": streams("critical", "warning")})[:2], ["Critical", "critical"])
        self.assertEqual(verdict({"state": "online", "streams": streams("warning", "ok")})[2], ["warning: Main stream: Zixi input has no signal for 50 s"])
        no_answer = verdict({"state": "no_answer", "age_s": 42, "streams": streams("ok", "ok")})
        self.assertEqual(no_answer[:2], ["Attention", "warning"])                       # an unanswering device is never shown as Healthy, even before the ladder says so
        self.assertEqual(no_answer[2], ["warning: The Zixi did not answer the last readings; the numbers shown are 42 s old"])

    def test_every_refusal_and_every_missing_reading_says_what_decides_the_alarm_instead(self):
        texts = pure("[zxVerdict(null).reasons[0].text, zxVerdict({zixi: {state: 'login_refused', streams: []}}).reasons[0].text, zxVerdict({zixi: {via: 'core-lost', state: 'no_answer', streams: []}}).reasons[0].text]")
        for text in texts:
            self.assertIn("studio PCs' multicast readings", text)

    def test_an_uptime_is_said_in_days_hours_and_minutes(self):
        for seconds, text in ((26134000, "302 days 11 h"), (86400, "1 day 0 h"), (7260, "2 h 1 min"), (125, "2 min"), (None, ""), (-5, "")):
            self.assertEqual(pure(f"zxUptime({json.dumps(seconds)})"), text, seconds)

    def test_the_fold_lines_say_the_load_the_inputs_and_the_verdict(self):
        z = {"load": {"cpu_pct": 14.9, "mem_pct": 30.5}, "inputs": [{"status": "Connected"}, {"status": "Offline"}], "outputs": [{"status": "Connected"}], "totals": {"in_kbps": 10033, "out_kbps": 10041}}
        self.assertEqual(pure(f"zxDeviceLine({json.dumps(z)})"), "CPU 15%, memory 31%, 1 of 2 inputs connected")
        self.assertEqual(pure(f"zxStatusLine({json.dumps(z)}, {{word: 'Attention'}})"), "Attention, in 10.03 Mbit/s, out 10.04 Mbit/s, 1 of 1 output connected")
        self.assertEqual(pure("zxDeviceLine({inputs: [{status: 'Connected'}]})"), "1 of 1 input connected")
        self.assertEqual(pure("zxDeviceLine({})"), "")

    def test_the_four_figures_come_from_what_the_zixi_reports_and_say_not_reported_instead_of_zero(self):
        snap = block()
        figures = pure(f"zxKpis({json.dumps(snap['zixi'])}).map(function (k) {{ return [k.label, k.value, k.sub]; }})")
        self.assertEqual(figures[0], ["Input", "10.03 Mbit/s", "2 of 2 inputs connected"])
        self.assertEqual(figures[1], ["Output to Site C", "10.04 Mbit/s", "2 of 2 outputs connected"])
        self.assertEqual(figures[2][:2], ["Round trip", "5 ms"])
        self.assertEqual(figures[3][0], "Packets lost, 5 min")
        bare = pure("zxKpis({totals: {}, inputs: [], outputs: []}).map(function (k) { return [k.label, k.value, k.sub]; })")
        self.assertEqual([item[1] for item in bare], ["not reported", "not reported", "not reported", "counting ..."])

    def test_the_facts_of_an_input_and_an_output_leave_out_what_the_device_did_not_say(self):
        snap = block(polls=3)
        z = snap["zixi"]
        facts = pure(f"zxInputFacts({json.dumps(z['inputs'][1])})")
        self.assertIn(["Packets per second", "491"], facts)
        self.assertIn(["Longest gap between packets", "79.8 ms"], facts)
        self.assertIn(["Stream alerts", "None"], facts)
        self.assertIn(["Transport stream check", "Passing"], facts)
        self.assertIn(["Since the Zixi started", "3 connections, 2 disconnections"], facts)
        out = pure(f"zxOutputFacts({json.dumps(z['outputs'][0])})")
        self.assertIn(["Round trip", "5 ms"], out)
        self.assertIn(["Recovery window", "4000 ms"], out)
        self.assertIn(["Since the Zixi started", "14 connections, 13 disconnections"], out)
        self.assertEqual(pure("zxOutputFacts({})"), [])
        self.assertEqual(pure("zxInputFacts({})"), [["Stream alerts", "None"]])                    # nothing invented: no zeros for what was not reported

    def test_one_connection_is_one_connection_not_one_connections(self):
        facts = pure("zxOutputFacts({connections: 1, disconnections: 1, stats: {}})")
        self.assertIn(["Since the Zixi started", "1 connection, 1 disconnection"], facts)

    def test_a_chart_top_is_a_plain_number_just_above_the_data_so_a_ten_megabit_feed_is_not_left_at_half_height(self):
        for value, want in ((9944, 12000), (10645, 12000), (5100, 6000), (10050, 12000), (1226, 1500), (8040, 10000), (100, 120), (0, 1), (None, 1), (20000, 25000), (99000, 120000)):
            self.assertEqual(pure(f"zxNiceTop({json.dumps(value)})"), want, value)

    def test_a_line_is_cut_where_a_number_is_missing_and_an_area_is_one_shape_for_each_unbroken_run(self):
        self.assertEqual(pure("zxSeries([0, 10], 100, 20, 10)"), "M0.0,20.0 L100.0,0.0")
        self.assertEqual(pure("zxSeries([0, null, 10, 10], 90, 20, 10)"), "M0.0,20.0 M60.0,0.0 L90.0,0.0")
        self.assertEqual(pure("zxSeries([5], 100, 20, 10)"), "")
        self.assertEqual(pure("zxSeries([5, null], 100, 20, 10)"), "")
        self.assertEqual(pure("zxSeries([5, 50, -3], 100, 20, 10)"), "M0.0,10.0 L50.0,0.0 L100.0,20.0")        # never leaves its box
        self.assertEqual(pure("zxAreas([0, 10], 100, 20, 10)"), ["M0.0,20 L0.0,20.0 L100.0,0.0 L100.0,20 Z"])
        self.assertEqual(len(pure("zxAreas([1, 2, null, 3, 4, 5], 100, 20, 10)")), 2)
        self.assertEqual(pure("zxAreas([1, null, 3], 100, 20, 10)"), [])
        self.assertEqual(pure("zxHistoryMinutes({step_s: 30, in_kbps: new Array(120)})"), 60)
        self.assertEqual(pure("zxHistoryMinutes({step_s: 30, in_kbps: new Array(122)})"), 60)                # a full hour is a step or two over, and is still an hour
        self.assertEqual(pure("zxHistoryMinutes({step_s: 30, in_kbps: new Array(20)})"), 10)
        self.assertEqual(pure("zxHistoryMinutes(null)"), 0)


# ---- 3. Drawing a real reading -------------------------------------------------------------------------------------------------------------------------
class DrawingTests(unittest.TestCase):
    def test_a_real_reading_makes_exactly_two_folds_in_his_order_and_stream_status_starts_open(self):
        out = eval_zixi([draw(block()), "document.getElementById('zx-body').children.map(function (c) { return [c.tag, c.className, c.children[0].children[0].textContent, c.open]; })"])[1]
        self.assertEqual(out, [["details", "enc-more enc-fold-dev", "Device and input", False], ["details", "enc-more enc-fold-stat", "Stream status", True]])

    def test_device_and_input_holds_the_device_first_and_then_the_inputs_main_stream_first(self):
        snap = block()
        titles = eval_zixi([draw(snap), f"__find({fold('dev')}, function (n) {{ return n.className === 'enc-title'; }}).map(function (n) {{ return n.textContent; }})",
                            f"__text({fold('dev')})"])
        self.assertEqual(titles[1], ["Device", "Inputs"])
        text = titles[2]
        for needle in ("CPU", "14.9%", "limit 90%", "Memory", "30.5% used", "of 7.9 GB", "Disk", "17.1% used", "Uptime", "302 days", "Network link", "1000 Mbit/s", "full duplex", "UDP receive errors",
                       "Raspberry Pi 5 Model B Rev 1.0", "Cortex-A76, 4 cores", "Debian GNU/Linux 12", "Main stream", "udp://@224.1.1.1:5005", "Backup stream", "udp://@224.1.1.1:5004", "UDP input", "5.11 Mbit/s",
                       "Largest allowed 8.00 Mbit/s", "Packets per second", "Longest gap between packets"):
            self.assertIn(needle, text, needle)
        self.assertLess(text.index("Main stream"), text.index("Backup stream"))

    def test_stream_status_reads_from_the_top_verdict_figures_chart_outputs_and_the_ladder_note(self):
        out = eval_zixi([draw(block()), f"{fold('stat')}.children[1].children.map(function (c) {{ return c.className.split(' ')[0]; }})", f"__text({fold('stat')})"])
        self.assertEqual(out[1], ["enc-health", "enc-kpis", "enc-chart", "enc-section", "enc-small"])
        text = out[2]
        for needle in ("Healthy", "Zixi Broadcaster (Raspberry Pi), the unit that sends the feed on to Site C", "Input", "Output to Site C", "Round trip", "Packets lost, 5 min",
                       "Input and output bitrate, last 60 minutes (the lowest reading in each 30 seconds, so a dip stays visible)", "Input from the encoder (UDP)", "Outputs to Site C",
                       "To Zixi Primary", "To Zixi Backup", "Push to Site C", "Connected", "5.00 Mbit/s", "Recovery window", "turns it amber after 45 seconds and critical after 60 seconds"):
            self.assertIn(needle, text, needle)
        self.assertNotIn("Collecting", text)

    def test_a_healthy_feed_shows_only_its_verdict_no_reasons_no_filler(self):
        out = eval_zixi([draw(block()), f"__find({fold('stat')}, function (n) {{ return n.className === 'enc-reasons'; }}).length"])
        self.assertEqual(out[1], 0)

    def test_the_closed_bars_carry_the_state_so_an_alarm_shows_without_opening_anything(self):
        lines = f"__find(document.getElementById('zx-body'), function (n) {{ return /^enc-fold-line /.test(n.className); }}).map(function (n) {{ return [n.className, n.textContent]; }})"
        out = eval_zixi([draw(block()), lines])[1]
        self.assertEqual(out[0], ["enc-fold-line enc-lv-nodata", "CPU 15%, memory 31%, 2 of 2 inputs connected"])
        self.assertEqual(out[1], ["enc-fold-line enc-lv-ok", "Healthy, in 10.03 Mbit/s, out 10.04 Mbit/s, 2 of 2 outputs connected"])

    def test_amber_and_red_show_the_stream_the_cause_and_a_not_connected_chip(self):
        def down(link):
            link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc(main_status="Connecting", main_kbps=0)
        amber = block(down, fault_seconds=45, polls=1)                                   # the fault is 50 s old when the card is drawn
        out = eval_zixi([draw(amber), f"__text({fold('stat')})", f"__find({fold('stat')}, function (n) {{ return /^enc-chip /.test(n.className); }}).map(function (n) {{ return n.className + ' | ' + n.textContent; }})",
                         f"__find(document.getElementById('zx-body'), function (n) {{ return /^enc-fold-line /.test(n.className); }})[1].textContent"])
        self.assertIn("Attention", out[1])
        self.assertIn("Main stream: Zixi output to Site C is down for", out[1])
        self.assertIn("enc-chip enc-st-not_connected | Connecting", out[2])
        self.assertTrue(out[3].startswith("Attention"))
        red = block(down, fault_seconds=65, polls=1)
        self.assertIn("Critical", eval_zixi([draw(red), f"__text({fold('stat')})"])[1])

    def test_a_missing_input_or_output_says_so_and_never_crashes(self):
        def broken(link):
            doc = fx.outputs_doc()
            doc["outputs"], doc["count"] = doc["outputs"][:1], 1
            link.docs[zf.OUTPUTS_PATH] = doc
        out = eval_zixi([draw(block(broken)), TEXT])[1]
        self.assertIn("The Zixi has no output for this stream", out)

    def test_the_standby_after_core_goes_quiet_says_unknown_and_what_decides_the_alarm(self):
        def lost(snap):
            snap["zixi"].update(via="core-lost", state="no_answer", word="UNKNOWN", age_s=44)
            for item in snap["zixi"]["streams"]:
                item.update(level=None, word=None, cause="", faulty_s=None)
        out = eval_zixi([draw(block(edit_block=lost)), "document.getElementById('zx-body').children[0].className", TEXT])
        self.assertEqual(out[1], "zx-note")
        self.assertIn("Core, which reads the Zixi, cannot be reached from this node, so the alarm uses the studio PCs' multicast readings", out[2])
        self.assertIn("Unknown", out[2])

    def test_a_refused_login_a_first_wait_and_no_zixi_each_say_so_in_one_note(self):
        def refused(snap):
            snap["zixi"].update(state="login_refused", word="LOGIN REFUSED", inputs=None, outputs=None)
        for edit, words in ((refused, "turned the saved login away"), (lambda s: s["zixi"].update(state="waiting", inputs=None), "Waiting for the first reading"), (lambda s: s.update(zixi=None), "no Zixi login is set up")):
            out = eval_zixi([draw(block(edit_block=edit)), "document.getElementById('zx-body').children.map(function (c) { return c.className; })", TEXT])
            self.assertEqual(out[1], ["zx-note"], words)
            self.assertIn(words, out[2])

    def test_each_fold_stays_as_the_person_left_it_through_the_next_frame(self):
        out = eval_zixi([draw(block()), f"[{fold('dev')}.open, {fold('stat')}.open]",
                         f"(function () {{ var d = {fold('dev')}, s = {fold('stat')}; d.open = true; d.listeners.toggle({{}}); s.open = false; s.listeners.toggle({{}}); return 0; }})()",
                         draw(block()), f"[{fold('dev')}.open, {fold('stat')}.open]"])
        self.assertEqual([out[1], out[4]], [[False, True], [True, False]])

    def test_the_multicast_fold_says_what_decides_the_alarm(self):
        out = eval_zixi([draw(block()), "document.getElementById('zx-pc-line').textContent", draw(block(edit_block=lambda s: s.update(basis="multicast"))), "document.getElementById('zx-pc-line').textContent"])
        self.assertEqual(out[1], "the alarm uses them only when the Zixi cannot be read")
        self.assertEqual(out[3], "deciding the alarm now")

    def test_text_from_the_device_is_only_ever_text_never_an_element(self):
        def hostile(snap):
            snap["zixi"]["inputs"][0]["label"] = HOSTILE
            snap["zixi"]["inputs"][0]["alerts"] = [HOSTILE]
            snap["zixi"]["outputs"][0]["name"] = HOSTILE
            snap["zixi"]["hardware"]["model"] = HOSTILE
            snap["zixi"]["streams"][0]["label"] = HOSTILE
            snap["zixi"]["streams"][0]["cause"] = HOSTILE
        out = eval_zixi([draw(block(edit_block=hostile)), TEXT, "__made.filter(function (t) { return t === 'img' || t === 'script' || t === 'iframe'; }).length"])
        self.assertIn(HOSTILE, out[1])
        self.assertEqual(out[2], 0)

    def test_nothing_that_identifies_a_device_a_customer_or_a_login_reaches_the_drawn_text(self):
        text = eval_zixi([draw(block()), TEXT])[1]
        for needle in ("203.0.113", "made-up", fx.LICENCE_ID, "pw-not-real", "192.168.", "acsrf", "MAIN STREAM_"):
            self.assertNotIn(needle, text, needle)

    def test_a_block_missing_parts_is_drawn_without_an_error(self):
        thin = {"basis": "zixi", "streams": [], "zixi": {"state": "online", "streams": [{"stream": "5005", "level": "ok", "input": "ok", "output": "ok", "input_index": None, "output_index": None}], "inputs": [], "outputs": []}}
        out = eval_zixi([draw(thin), TEXT])
        self.assertIn("Device and input", out[1])
        self.assertIn("The Zixi has no input for this stream", out[1])

    def test_counts_of_one_read_in_correct_english(self):
        def single(snap):
            z = snap["zixi"]
            z["inputs"], z["outputs"] = z["inputs"][1:], z["outputs"][:1]
            z["streams"] = [dict(z["streams"][0], input_index=0, output_index=0)]
            z["inputs"][0].update(connections=1, disconnections=1)
        text = eval_zixi([draw(block(edit_block=single)), TEXT])[1]
        for needle in ("1 of 1 input connected", "1 of 1 output connected", "1 connection, 1 disconnection"):
            self.assertIn(needle, text, needle)
        for wrong in ("1 inputs", "1 outputs", "1 connections", "1 disconnections", "1 pushes"):
            self.assertNotIn(wrong, text, wrong)


if __name__ == "__main__":
    unittest.main(verbosity=2)
