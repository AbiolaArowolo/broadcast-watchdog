# File:         test_latency_card.py
# Purpose:      Tests of the redesigned Latency card on the control page (his request, 2026-11-23: "give some life into the latency, good analytics reporting and liquid glass design"): the key
#               figures (round trip with a verdict and a small live chart, how many studios both nodes hear in step, the quietest studio), one glass card per studio with two bars and a verdict in
#               words, bars that are updated in place so they glide, thresholds that mean something, honest handling of a node that is not reached, and nothing written as markup.
# Inputs:       The control page text (super user and admin); Node runs the page's own functions (cut out of the page) against a small stand-in for the page.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/control_access.py; ops/test_maintenance_panel.py (its page stand-in and function cutter); Node.
"""Run: python ops/test_latency_card.py"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
sys.path.insert(0, str(OPS.parent / "core-listener"))
import test_maintenance_panel as tmp  # noqa: E402

SUPER, ADMIN = tmp.SUPER, tmp.ADMIN
T = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

FUNCTIONS = ["ago", "latVerdict", "latencyModel", "latSummary", "latSecondsText", "latWidth", "latBarRow", "latPaintBar", "latSpark", "latTone", "renderLatency"]
IDS = ["lat-sub", "lat-trip", "lat-trip-unit", "lat-trip-word", "lat-k-trip", "lat-spark", "lat-step", "lat-step-of", "lat-step-word", "lat-k-step", "lat-slow-name", "lat-slow-age", "studios"]

EXTRA = "".join(f'nodes["{i}"] = makeNode("div");\n' for i in IDS) + r"""
function flat(n) { return [n.text].concat(n.children.map(flat)).join(" ").split(" ").filter(Boolean).join(" "); }
function ids(i) { return nodes[i]; }
"""


def node(ages, **extra):
    """What one node reports: its own clock and when it last heard each studio (an age in seconds before that clock)."""
    return {"server_time_utc": T.isoformat(), "studios": {name: (T - timedelta(seconds=age)).isoformat() for name, age in ages.items()}, **extra}


def run(body):
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    state_lines = "\n".join(re.search(rf"^  var {name} = .*$", SUPER, flags=re.M).group(0) for name in ("LAT_SCALE_S", "latHistory"))
    functions = "\n".join(tmp.source(SUPER, name) for name in FUNCTIONS)
    program = tmp.STUBS + EXTRA + "\n" + state_lines + "\n" + functions + "\n(async function () {\n" + body + "\n})().then(function (out) { console.log(JSON.stringify(out)); });"
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError("node failed: " + done.stderr[-1500:])
    return json.loads(done.stdout)


def model(mine, theirs):
    return run(f"return latencyModel({json.dumps(mine)}, {json.dumps(theirs)});")


LIVE_MINE = node({"BACKUP-SERVER": 5.5, "SITE-A": 26.1, "MAIN": 0.4, "SITE-B": 19.9})
LIVE_THEIRS = node({"BACKUP-SERVER": 5.5, "SITE-A": 25.6, "MAIN": 0.4, "SITE-B": 19.8}, reachable=True, round_trip_ms=83)


class ModelTests(unittest.TestCase):
    pass  # a test that needs an unpublished document was removed
    def test_the_difference_thresholds_are_two_and_ten_seconds_and_say_which_node_is_behind(self):
        cases = [(0.0, "sync", "In step"), (2.0, "sync", "In step"), (2.1, "skew", "Other node 2.1 s behind"), (10.0, "skew", "Other node 10.0 s behind"), (10.1, "off", "Other node 10.1 s behind"),
                 (-6.0, "skew", "Other node 6.0 s ahead"), (-12.0, "off", "Other node 12.0 s ahead")]
        for diff, state, text in cases:
            with self.subTest(diff=diff):
                m = model(node({"S": 20.0}), node({"S": 20.0 + diff}, reachable=True, round_trip_ms=50))          # a base age of 20 s: an age can never be negative, so the other node must stay above zero
                self.assertEqual((m["rows"][0]["state"], m["rows"][0]["text"]), (state, text))

    def test_the_round_trip_verdict_changes_at_150_and_400_ms_and_an_unknown_one_is_not_guessed(self):
        out = run("return [null, 0, 149, 150, 399, 400, 2500].map(latVerdict);")
        self.assertEqual([item["word"] for item in out], ["Not measured", "Fast", "Fast", "Fine", "Fine", "Slow", "Slow"])
        self.assertEqual([item["tone"] for item in out], ["none", "good", "good", "ok", "ok", "bad", "bad"])
        for odd in ("83", None, float("nan")):
            m = model(LIVE_MINE, {**LIVE_THEIRS, "round_trip_ms": odd if odd == odd else None})
            self.assertIsNone(m["trip"], odd)                                                                      # a number that is not a number is "not measured", never shown as a figure

    def test_a_studio_one_node_cannot_see_is_said_in_words_not_averaged_in(self):
        m = model(node({"ONLY-HERE": 4.0, "BOTH": 4.0}), node({"BOTH": 4.0, "ONLY-THERE": 3.0}, reachable=True, round_trip_ms=20))
        by = {row["name"]: row for row in m["rows"]}
        self.assertEqual((by["ONLY-HERE"]["state"], by["ONLY-HERE"]["text"]), ("missing", "No copy on the other node"))
        self.assertEqual((by["ONLY-THERE"]["state"], by["ONLY-THERE"]["text"]), ("missing", "Not heard here"))
        self.assertEqual(m["inStep"], 1)

    def test_an_unreachable_node_gives_no_round_trip_no_difference_and_says_why(self):
        m = model(LIVE_MINE, {"node": "VPS", "reachable": False, "reason": "no answer"})
        self.assertIsNone(m["trip"])
        self.assertEqual(m["verdict"]["word"], "Not measured")
        self.assertEqual({row["text"] for row in m["rows"]}, {"Other node not reached"})
        self.assertEqual(m["inStep"], 0)
        self.assertIsNone(m["rows"][0]["b"])

    def test_a_node_that_is_not_reached_shows_no_round_trip_even_if_an_old_figure_is_still_attached(self):
        m = model(LIVE_MINE, {"node": "VPS", "reachable": False, "round_trip_ms": 83})
        self.assertIsNone(m["trip"])
        self.assertEqual(m["verdict"]["word"], "Not measured")

    def test_the_summary_line_counts_with_the_noun_agreeing_and_never_invents_a_trip(self):
        self.assertEqual(run(f"return latSummary(latencyModel({json.dumps(LIVE_MINE)}, {json.dumps(LIVE_THEIRS)}));"), "Round trip 83 ms (fast), 4 of 4 studios in step")
        one = run(f"return latSummary(latencyModel({json.dumps(node({'A': 1}))}, {json.dumps(node({'A': 1}, reachable=True, round_trip_ms=500))}));")
        self.assertEqual(one, "Round trip 500 ms (slow), 1 of 1 studio in step")
        self.assertEqual(run(f"return latSummary(latencyModel({json.dumps(node({}))}, {json.dumps({'reachable': False})}));"), "Round trip not measured")

    def test_the_model_changes_nothing_it_is_given(self):
        out = run(f"var a = {json.dumps(LIVE_MINE)}, b = {json.dumps(LIVE_THEIRS)}; latencyModel(a, b); return [a, b];")
        self.assertEqual(out, [LIVE_MINE, LIVE_THEIRS])

    def test_a_name_with_odd_characters_is_just_a_name(self):
        m = model(node({"<b>X</b>": 3.0}), node({"<b>X</b>": 3.0}, reachable=True, round_trip_ms=10))
        self.assertEqual(m["rows"][0]["name"], "<b>X</b>")


class DrawingTests(unittest.TestCase):
    def draw(self, mine, theirs, body="return null;", again=None):
        second = f"renderLatency({json.dumps(again[0])}, {json.dumps(again[1])});" if again else ""
        return run(f"renderLatency({json.dumps(mine)}, {json.dumps(theirs)}); {second}\n{body}")

    pass  # a test that needs an unpublished document was removed
    def test_a_bar_is_as_long_as_the_age_on_a_sixty_second_scale_with_a_sliver_for_nothing_and_a_cap(self):
        out = run("return [null, 0, 0.4, 15, 30, 60, 120].map(latWidth);")
        self.assertEqual(out, [0, 2, 2, 25, 50, 100, 100])

    def test_every_bar_has_a_text_label_and_says_when_there_is_no_reading(self):
        out = self.draw(node({"S": 30.0}), {"reachable": False}, """var card = ids("studios").children[0]; return card.children.slice(1).map(function (r) { return [r.children[1].attrs.role, r.children[1].attrs["aria-label"]]; });""")
        self.assertEqual(out, [["img", "S, this node: 30.0 seconds ago"], ["img", "S, the other node: no reading"]])

    def test_a_refresh_with_the_same_studios_updates_the_same_cards_so_the_bars_can_glide(self):
        out = self.draw(node({"S": 5.0}), node({"S": 5.0}, reachable=True, round_trip_ms=40), """
            return null;""")
        out = run(f"""renderLatency({json.dumps(node({"S": 5.0}))}, {json.dumps(node({"S": 5.0}, reachable=True, round_trip_ms=40))});
            var card = ids("studios").children[0]; card.marker = "same card"; var fill = card.children[1].children[1].children[0]; var first = fill.style.width;
            renderLatency({json.dumps(node({"S": 30.0}))}, {json.dumps(node({"S": 41.0}, reachable=True, round_trip_ms=40))});
            var after = ids("studios").children[0];
            return {{same: after.marker === "same card", first: first, now: fill.style.width, otherNow: after.children[2].children[1].children[0].style.width, chip: after.children[0].children[1].className}};""")
        self.assertTrue(out["same"])                                                                                # the card was not thrown away
        self.assertEqual((out["first"], out["now"], out["otherNow"]), ("8.3%", "50.0%", "68.3%"))                  # the same bar element got a new width: that is what makes it glide
        self.assertEqual(out["chip"], "lat-chip off")                                                              # 11 s apart is more than ten seconds

    def test_a_different_set_of_studios_builds_the_cards_again(self):
        out = run(f"""renderLatency({json.dumps(node({"A": 1.0, "B": 2.0}))}, {json.dumps(node({"A": 1.0, "B": 2.0}, reachable=True, round_trip_ms=10))});
            renderLatency({json.dumps(node({"A": 1.0, "C": 2.0, "D": 3.0}))}, {json.dumps(node({"A": 1.0, "C": 2.0, "D": 3.0}, reachable=True, round_trip_ms=10))});
            return ids("studios").children.map(function (c) {{ return c.children[0].children[0].text; }});""")
        self.assertEqual(out, ["A", "C", "D"])

    def test_the_key_figures_for_a_fast_link(self):
        out = self.draw(LIVE_MINE, LIVE_THEIRS, """return {sub: ids("lat-sub").text, trip: ids("lat-trip").text + ids("lat-trip-unit").text, word: ids("lat-trip-word").text, tripTone: ids("lat-k-trip").className,
            step: ids("lat-step").text + ids("lat-step-of").text, stepWord: ids("lat-step-word").text, stepTone: ids("lat-k-step").className, slow: ids("lat-slow-name").text, slowAge: ids("lat-slow-age").text};""")
        self.assertEqual(out, {"sub": "Round trip 83 ms (fast), 4 of 4 studios in step", "trip": "83 ms", "word": "Fast", "tripTone": "lat-kpi tone-good", "step": "4 / 4", "stepWord": "Both nodes agree",
                               "stepTone": "lat-kpi tone-good", "slow": "SITE-A", "slowAge": "26.1 s since it last reported"})

    def test_a_slow_link_and_a_node_that_is_behind_change_the_tone_and_say_so_in_words(self):
        out = self.draw(node({"A": 5.0, "B": 5.0, "C": 5.0}), node({"A": 5.0, "B": 20.0, "C": 18.0}, reachable=True, round_trip_ms=900),
                        """return {word: ids("lat-trip-word").text, tripTone: ids("lat-k-trip").className, step: ids("lat-step").text + ids("lat-step-of").text, stepWord: ids("lat-step-word").text, stepTone: ids("lat-k-step").className};""")
        self.assertEqual(out, {"word": "Slow", "tripTone": "lat-kpi tone-bad", "step": "1 / 3", "stepWord": "A node is behind on 2 studios", "stepTone": "lat-kpi tone-ok"})
        one = self.draw(node({"A": 5.0, "B": 5.0}), node({"A": 5.0, "B": 20.0}, reachable=True, round_trip_ms=90), """return ids("lat-step-word").text;""")
        self.assertEqual(one, "A node is behind on 1 studio")                                                        # the noun agrees with the count

    def test_an_unreachable_other_node_shows_dashes_and_the_reason_not_a_made_up_figure(self):
        out = self.draw(LIVE_MINE, {"node": "VPS", "reachable": False}, """return {trip: ids("lat-trip").text, unit: ids("lat-trip-unit").text, word: ids("lat-trip-word").text, tone: ids("lat-k-trip").className, step: ids("lat-step-word").text};""")
        self.assertEqual(out, {"trip": "-", "unit": "", "word": "Other node not reached", "tone": "lat-kpi tone-none", "step": "A node is behind on 4 studios"})

    def test_no_studio_at_all_is_said_plainly(self):
        out = self.draw(node({}), node({}, reachable=True, round_trip_ms=30), """return {step: ids("lat-step").text, of: ids("lat-step-of").text, word: ids("lat-step-word").text, slow: ids("lat-slow-name").text + "|" + ids("lat-slow-age").text, cards: ids("studios").children.length};""")
        self.assertEqual(out, {"step": "-", "of": "", "word": "No studio heard yet", "slow": "-|No studio heard yet", "cards": 0})

    def test_the_small_chart_grows_one_bar_per_reading_keeps_the_last_thirty_six_and_scales_honestly(self):
        out = run(f"""var m = {json.dumps(LIVE_MINE)}; var counts = [];
            for (var i = 0; i < 40; i += 1) {{ renderLatency(m, {{reachable: true, round_trip_ms: 50 + (i % 5) * 50, studios: {{}}, server_time_utc: m.server_time_utc}}); counts.push(ids("lat-spark").children.length); }}
            var heights = ids("lat-spark").children.map(function (b) {{ return parseInt(b.style.height, 10); }});
            return {{first: counts[0], third: counts[2], last: counts[39], max: Math.max.apply(null, heights), min: Math.min.apply(null, heights)}};""")
        self.assertEqual((out["first"], out["third"], out["last"]), (1, 3, 36))
        self.assertEqual((out["max"], out["min"]), (100, 18))                                                         # the biggest reading fills the chart, the smallest keeps a visible stub

    def test_a_flat_history_is_drawn_level_and_a_missing_reading_adds_no_bar(self):
        out = run(f"""var m = {json.dumps(LIVE_MINE)}; var t = {{reachable: true, round_trip_ms: 80, studios: {{}}, server_time_utc: m.server_time_utc}};
            renderLatency(m, t); renderLatency(m, t); var level = ids("lat-spark").children.map(function (b) {{ return b.style.height; }});
            renderLatency(m, {{reachable: false}}); return {{level: level, after: ids("lat-spark").children.length}};""")
        self.assertEqual(out, {"level": ["55%", "55%"], "after": 2})

    def test_a_studio_name_that_looks_like_markup_is_plain_text(self):
        out = self.draw(node({"<img src=x onerror=alert(1)>": 3.0}), node({"<img src=x onerror=alert(1)>": 3.0}, reachable=True, round_trip_ms=20), """return flat(ids("studios")) + " " + ids("lat-slow-name").text;""")
        self.assertIn("<img src=x onerror=alert(1)>", out)
        body = "".join(tmp.source(SUPER, name) for name in FUNCTIONS)
        for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, body)


class PageTests(unittest.TestCase):
    def test_the_super_users_page_has_the_new_card_and_render_calls_it(self):
        for needle in ('id="latency"', 'id="lat-sub"', 'id="lat-spark"', 'id="studios"', 'class="lat-studios"', "Studios in step", "Quietest studio", "Round trip"):
            self.assertIn(needle, SUPER, needle)
        self.assertIn("renderLatency(mine, theirs);", tmp.source(SUPER, "render"))

    def test_the_old_table_and_the_long_sentence_are_gone(self):
        for old in ('<th scope="col">This node heard</th>', 'id="trip"', "Round trip from this node to the other node", "other is "):
            self.assertNotIn(old, SUPER, old)

    def test_an_admin_never_gets_the_card_its_script_or_its_style(self):
        bare = re.sub(r"<style>.*?</style>", "", ADMIN, flags=re.S)
        for needle in ('id="latency"', "renderLatency", "latencyModel", 'id="studios"'):
            self.assertNotIn(needle, bare, needle)
        self.assertNotIn(".lat-kpi", re.search(r"<style>.*?</style>", ADMIN, flags=re.S).group(0))

    def test_the_bars_only_animate_for_someone_who_has_not_asked_for_less_motion(self):
        css = re.search(r"<style>.*?</style>", SUPER, flags=re.S).group(0)
        block = css[css.index(".lat-kpis"):css.index(".pill-maint")]
        lines = [line.strip() for line in block.splitlines() if "transition" in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(line.startswith("@media (prefers-reduced-motion:no-preference)"), line)                # every transition sits inside the no-motion-preference rule
        self.assertIn("@media (prefers-reduced-motion:no-preference) { .lat-fill { transition:width .8s var(--g-ease); }", css)

    def test_the_verdict_tones_are_glass_tints_and_the_words_carry_the_meaning(self):
        css = re.search(r"<style>.*?</style>", SUPER, flags=re.S).group(0)
        for tone, rgb in (("good", "61,220,151"), ("ok", "245,165,36"), ("bad", "255,77,94")):
            rule = re.search(rf"\.lat-kpi\.tone-{tone} \{{[^}}]*\}}", css).group(0)
            self.assertIn(f"rgba({rgb}", rule)
            self.assertIn("linear-gradient(155deg", rule)

    def test_the_style_only_uses_colours_the_page_defines(self):
        css = re.search(r"<style>.*?</style>", SUPER, flags=re.S).group(0)
        block = css[css.index(".lat-kpis"):css.index(".pill-maint")]
        for name in set(re.findall(r"var\((--[a-z-]+)\)", block)):
            with self.subTest(colour=name):
                self.assertIn(name + ":", SUPER)

    def test_the_page_is_still_ascii_and_compiles(self):
        self.assertTrue(SUPER.isascii())
        self.assertNotIn(chr(0x2014), SUPER)
        self.assertNotIn(chr(0xA7), SUPER)
        script = SUPER[SUPER.rindex("<script>") + len("<script>"):SUPER.rindex("</script>")]
        done = subprocess.run([shutil.which("node"), "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=script, capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-600:])


if __name__ == "__main__":
    unittest.main(verbosity=1)
