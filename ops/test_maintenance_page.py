# File:         test_maintenance_page.py
# Purpose:      Tests of how the monitoring dashboard shows a playout that the super user put in maintenance (the unpublished design notes): its tile says Maintenance in a calm indigo no alarm uses,
#               it is neither On air nor Off air, it is not counted as healthy or as a problem, the banner and the counter say so in plain words (a count and its noun always agree), it is
#               never listed as an incident, and it can never reach the siren.
# Inputs:       The dashboard page text; Node runs the page's own functions (cut out of the page, not copied) against small stand-ins for the page.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/dashboard.py; ops/test_staff_critical.py (renders the page); Node.
"""Run: python ops/test_maintenance_page.py"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_staff_critical as tsc  # noqa: E402

PAGE = tsc.DASH_PAGE
MAINT_RGB = "255,96,112"          # a soft water red (his choice, 2026-11-23), told apart from a real alarm by being glass and never animated

STUBS = r"""
function el(tag, text, cls) { return { tag: tag, text: text === undefined ? "" : text, cls: cls || "", kids: [], appendChild: function (kid) { this.kids.push(kid); return kid; }, setAttribute: function () {} }; }
var banner = { className: "", textContent: "", kids: [], appendChild: function (kid) { this.kids.push(kid); return kid; } };
var uiState = { blind: false, lastData: { site_c_feed: null } };
function vzAlarmLines() { return []; }
function vzBannerTitle(count) { return count + " critical"; }
var counterCalls = [];
function setCounter(id, number, note, tone) { counterCalls.push({ id: id, number: number, note: note, tone: tone }); }
function counter() { return { unit: {} }; }
function st(label, level) { return { endpoint: { label: label }, status: { level: level, label: level } }; }
var ENDPOINTS = [];
function titleCase(text) { return String(text); }
function ageText() { return "just now"; }
function numericValue(value) { return typeof value === "number" ? value : null; }
function eventIsFailureLike() { return false; }
"""


def function_source(name):
    """The page's own text of one function, cut out by matching its braces (so the test runs what the page runs, not a copy)."""
    start = PAGE.index(f"  function {name}(")
    depth, position = 0, PAGE.index("{", start)
    while True:
        char = PAGE[position]
        depth += 1 if char == "{" else (-1 if char == "}" else 0)
        position += 1
        if depth == 0:
            return PAGE[start:position]


def run(names, body):
    """Runs the named page functions with the stand-ins and returns what `body` returns (as JSON)."""
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    program = STUBS + "\n" + "\n".join(function_source(name) for name in names) + "\nconsole.log(JSON.stringify((function () {\n" + body + "\n})()));"
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError("node failed: " + done.stderr[-1200:])
    return json.loads(done.stdout)


def banner_for(*levels):
    """The banner the page paints for playouts at these levels (named P1, P2, ...): its class, title and second line."""
    states = ", ".join(f'st("P{index + 1}", "{level}")' for index, level in enumerate(levels))
    out = run(["renderBanner"], f"renderBanner([{states}]); var copy = banner.kids[1]; return {{ cls: banner.className, title: copy.kids[0].text, sub: copy.kids[1] ? copy.kids[1].text : '' }};")
    return out


def counters_for(*levels):
    states = ", ".join(f'st("P{index + 1}", "{level}")' for index, level in enumerate(levels))
    return run(["renderCounters"], f"renderCounters([{states}], null); return counterCalls[0];")


class LevelWordsTests(unittest.TestCase):
    def test_the_level_has_its_own_class_word_and_badge(self):
        out = run(["statusClass", "badgeText", "badgeClassForLevel"],
                  'var s = { level: "maintenance" }; return [statusClass(s), badgeText(s), badgeClassForLevel("maintenance")];')
        self.assertEqual(out, ["status-maintenance", "Maintenance", "badge-maintenance"])

    def test_the_other_levels_are_unchanged(self):
        out = run(["statusClass", "badgeText", "badgeClassForLevel"],
                  'return ["critical", "warning", "attention", "offline", "healthy"].map(function (l) { return [statusClass({ level: l }), badgeText({ level: l }), badgeClassForLevel(l)]; });')
        self.assertEqual(out, [["status-critical", "Critical", "badge-critical"], ["status-warning", "Warn", "badge-warn"], ["status-attention", "Attention", "badge-attention"],
                               ["status-offline", "Offline", "badge-attention"], ["status-healthy", "Healthy", ""]])

    def test_the_backends_level_reaches_the_page_as_a_maintenance_tile(self):
        out = run(["statusClass", "badgeClassForLevel", "endpointStateFromBackend"],
                  'var s = endpointStateFromBackend({ endpoint_id: "MAIN-USA", source_id: "MAIN", status_level: "maintenance", status_label: "Maintenance", root_cause: "Maintenance mode", '
                  'status_detail: "MAIN-USA is in maintenance.", recent_events: [] }); return [s.status.level, s.status.label, s.statusClass, s.status.badgeClass];')
        self.assertEqual(out, ["maintenance", "Maintenance", "status-maintenance", "badge-maintenance"])


class AirStatusTests(unittest.TestCase):
    def air(self, level, stale=False):
        return run(["airStatus"], f'return airStatus({{ status: {{ level: "{level}" }} }}, {{ stale: {json.dumps(stale)} }});')

    def test_a_playout_in_maintenance_is_neither_on_air_nor_off_air(self):
        self.assertEqual(self.air("maintenance"), {"text": "In maintenance", "mode": "stale"})

    def test_maintenance_wins_even_when_the_name_is_fresh(self):
        self.assertEqual(self.air("maintenance", stale=False)["text"], "In maintenance")
        self.assertEqual(self.air("maintenance", stale=True)["text"], "In maintenance")

    def test_the_old_words_are_unchanged(self):
        self.assertEqual(self.air("critical"), {"text": "Off air", "mode": "off"})
        self.assertEqual(self.air("healthy"), {"text": "On air", "mode": "live"})
        self.assertEqual(self.air("healthy", stale=True), {"text": "Last reported", "mode": "stale"})

    def test_the_progress_bar_says_in_maintenance_and_is_drawn_dim(self):
        out = run(["paintProgress"],
                  'var parts = { wrap: {}, base: "now-progress", fill: { style: {} }, time: {} }; '
                  'paintProgress(parts, { status: { level: "maintenance" }, nowPlaying: { missing: false, title: "x" } }, { elapsed: 10, duration: 100, stale: false, paused: false }); '
                  'return [parts.wrap.className, parts.time.textContent, parts.fill.style.width];')
        self.assertEqual(out, ["now-progress is-stale", "In maintenance", "0.0%"])


class BannerTests(unittest.TestCase):
    def test_one_playout_in_maintenance_is_said_in_the_singular_and_the_rest_are_healthy(self):
        out = banner_for("maintenance", "healthy", "healthy", "healthy", "healthy", "healthy")
        self.assertEqual(out, {"cls": "banner status-maintenance", "title": "1 playout is in maintenance", "sub": "Alarms are off for P1. The other 5 playouts are healthy."})

    def test_the_count_and_its_noun_agree_at_every_count(self):
        for count in range(1, 7):
            with self.subTest(count=count):
                out = banner_for(*(["maintenance"] * count + ["healthy"] * (6 - count)))
                self.assertEqual(out["title"], "1 playout is in maintenance" if count == 1 else f"{count} playouts are in maintenance")
                others = 6 - count
                tail = "" if others == 0 else (" The other playout is healthy." if others == 1 else f" The other {others} playouts are healthy.")
                self.assertTrue(out["sub"].endswith(tail), out["sub"])
                self.assertNotIn("1 playouts", out["title"] + out["sub"])
                self.assertNotIn("1 are", out["sub"])

    def test_the_names_are_listed(self):
        out = banner_for("maintenance", "healthy", "maintenance", "healthy", "healthy", "healthy")
        self.assertTrue(out["sub"].startswith("Alarms are off for P1, P3."), out["sub"])

    def test_a_real_problem_elsewhere_still_wins_the_banner(self):
        self.assertEqual(banner_for("maintenance", "critical", "healthy")["cls"], "banner status-critical")
        self.assertEqual(banner_for("maintenance", "attention", "healthy")["cls"], "banner status-attention")
        self.assertEqual(banner_for("maintenance", "warning", "healthy")["cls"], "banner status-warning")

    def test_with_nothing_in_maintenance_the_old_healthy_words_remain(self):
        self.assertEqual(banner_for("healthy", "healthy"), {"cls": "banner status-healthy", "title": "All six playout endpoints are healthy", "sub": ""})


class CounterTests(unittest.TestCase):
    def test_a_playout_in_maintenance_is_not_counted_healthy(self):
        out = counters_for("maintenance", "healthy", "healthy")
        self.assertEqual((out["number"], out["note"], out["tone"]), (2, "1 in maintenance", "maint"))

    def test_a_critical_playout_still_makes_the_counter_red(self):
        out = counters_for("maintenance", "critical", "healthy")
        self.assertEqual((out["number"], out["note"], out["tone"]), (1, "1 critical", "alarm"))

    def test_a_watch_playout_and_a_maintenance_one_are_both_said(self):
        out = counters_for("maintenance", "attention", "healthy")
        self.assertEqual((out["number"], out["note"], out["tone"]), (1, "1 on watch, 1 in maintenance", "watch"))

    def test_nothing_in_maintenance_reads_as_before(self):
        self.assertEqual(counters_for("healthy", "healthy")["note"], "All clear")
        self.assertEqual(counters_for("healthy", "healthy")["tone"], "good")


class NotAnIncidentOrAnAlarmTests(unittest.TestCase):
    def test_the_incident_list_leaves_a_playout_in_maintenance_out(self):
        feed = function_source("renderIncidentFeed")
        self.assertIn('state.status.level !== "healthy" && state.status.level !== "maintenance"', feed)

    def test_the_siren_listens_to_critical_alone(self):
        line = next(row for row in PAGE.splitlines() if "uiState.criticalActive =" in row)
        self.assertIn('state.status.level === "critical"', line)
        self.assertNotIn("maintenance", line)

    def test_the_overall_level_and_the_watch_counts_do_not_count_maintenance_as_a_problem(self):
        out = run(["overallLevel"], 'return [overallLevel([st("a", "maintenance"), st("b", "healthy")]), overallLevel([st("a", "maintenance")])];')
        self.assertEqual(out, ["healthy", "healthy"])
        for name in ("renderCounters", "renderTopologyStack"):
            body = function_source(name)
            watch_line = next(row for row in body.splitlines() if "var watch =" in row)
            self.assertNotIn("maintenance", watch_line)


class LookTests(unittest.TestCase):
    def test_the_water_red_is_defined_once_and_used_by_name_and_is_not_the_alarm_red(self):
        self.assertEqual(PAGE.count(MAINT_RGB), 1)
        self.assertIn("--maint-rgb:" + MAINT_RGB, PAGE)
        self.assertNotIn("--red-rgb:" + MAINT_RGB, PAGE)                                                    # a different value from the alarm's own red

    def test_every_place_a_level_picks_a_tone_has_a_maintenance_rule(self):
        for selector in (".banner.status-maintenance", ".badge-maintenance", ".endpoint-tile.status-maintenance", ".stack-node.status-maintenance", ".holo-node.status-maintenance",
                         ".holo-link.status-maintenance .holo-base", ".counter.tone-maint"):
            with self.subTest(selector=selector):
                self.assertIn(selector, PAGE)

    def test_the_maintenance_rules_use_the_one_variable_and_never_an_alarm_colour_word(self):
        rules = [row for row in PAGE.splitlines() if row.lstrip().startswith(".") and ("status-maintenance" in row or "badge-maintenance" in row or "tone-maint" in row)]
        self.assertGreaterEqual(len(rules), 8)
        for row in rules:
            self.assertIn("maint-rgb", row)
            self.assertNotRegex(row, r"red|orange|yellow|green")

    def test_a_playout_in_maintenance_turns_the_whole_card_to_water_red_glass_everywhere_it_is_drawn(self):
        """His words, 2026-11-23: "when in maintenance mode the colour should change, like liquid glass"."""
        rule = next(row for row in PAGE.splitlines() if row.startswith(".endpoint-tile.status-maintenance, .holo-node.status-maintenance"))
        for selector in (".endpoint-tile.status-maintenance", ".holo-node.status-maintenance", ".stack-node.status-maintenance", ".banner.status-maintenance"):
            self.assertIn(selector, rule)
        for part in ("border-color:rgba(var(--maint-rgb),.55)", "linear-gradient(158deg, rgba(var(--maint-rgb),.38)", "var(--glass-fill)", "0 22px 54px rgba(var(--maint-rgb),.26)", "inset 0 1px 0 rgba(255,228,232,.42)"):
            self.assertIn(part, rule)
        self.assertNotRegex(rule, r"red|orange|yellow|green")
        screen = next(row for row in PAGE.splitlines() if row.startswith(".endpoint-tile.status-maintenance .screen"))
        self.assertIn("rgba(var(--maint-rgb),.26)", screen)                                              # the inner screen is tinted too, not left grey inside a red card

    def test_maintenance_is_never_animated_and_never_sirens_so_it_cannot_be_taken_for_an_alarm(self):
        """The red is his choice; what keeps it from reading as a fault is that it is a still tint: an alarm pulses and sounds, maintenance does neither."""
        for row in PAGE.splitlines():
            if "status-maintenance" in row or "badge-maintenance" in row or "tone-maint" in row:
                self.assertNotIn("animation", row, row)
        edge = next(row for row in PAGE.splitlines() if "animation:criticalPulse" in row)
        self.assertIn("status-critical", edge)                                                                # the edge belongs to the alarm alone
        self.assertNotIn("maintenance", edge)

    def test_the_tile_head_wraps_so_the_longest_badge_word_is_never_clipped_or_over_the_name(self):
        for rule in (".tile-top { flex-wrap:wrap;", ".tile-top > div:first-child { flex:1 1 5rem; }", ".tile-top > .badge { flex:none; }"):
            with self.subTest(rule=rule):
                self.assertIn(rule, PAGE)

    def test_the_whole_dashboard_script_still_compiles(self):
        script = PAGE[PAGE.index("<script>") + len("<script>"):PAGE.rindex("</script>")]
        done = subprocess.run([shutil.which("node"), "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=script, capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-600:])

    def test_the_page_is_still_ascii_and_free_of_the_forbidden_characters(self):
        self.assertTrue(PAGE.isascii())
        self.assertNotIn(chr(0x2014), PAGE)
        self.assertNotIn(chr(0xA7), PAGE)
        self.assertIsNone(re.search(r"[\U0001F300-\U0001FAFF]", PAGE))


if __name__ == "__main__":
    unittest.main(verbosity=1)
