# File:         test_incident_view.py
# Purpose:      Tests of the categorised "Every incident" list in the control page's Incident reports (the unpublished design notes part 22, his request of 2026-11-22): every incident lands in exactly one
#               category by what went red, the real causes the system produces map where a person would expect, a bar chart counts them, a category opens by itself only when it holds an open
#               incident and keeps what the person did, each incident is a short card whose details (every fact the old table's detail row had) are folded, and nothing is written as markup.
# Inputs:       The control page text (super user and admin) and the shared component; Node runs the component's real script together with the page's own fact-building functions.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/control_access.py, incident_view.py; ops/test_maintenance_panel.py (its page stand-in and function cutter); Node.
"""Run: python ops/test_incident_view.py"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
sys.path.insert(0, str(OPS.parent / "core-listener"))
import test_maintenance_panel as tmp  # noqa: E402
from app import incident_view  # noqa: E402

SUPER, ADMIN = tmp.SUPER, tmp.ADMIN

PAGE_FUNCTIONS = ["staffSpan", "repClock", "repTimes", "repAfter", "repClipText", "repNoteText", "repFoundText", "repAnswerText", "repOnShiftText", "repLengthText", "repFacts", "repBarPct", "mxCountWord"]

EXTRA = r"""
var repOpen = {};
nodes["rep-cats"] = makeNode("div"); nodes["rep-groups"] = makeNode("div");
function flat(n) { return [n.text].concat(n.children.map(flat)).join(" ").split(" ").filter(Boolean).join(" "); }
function findAll(n, pred, out) { out = out || []; if (pred(n)) { out.push(n); } n.children.forEach(function (c) { findAll(c, pred, out); }); return out; }
function byClass(n, cls) { return findAll(n, function (x) { return x.className.split(" ").indexOf(cls) !== -1; }); }
function folds() { return nodes["rep-groups"].children; }
function foldName(f) { return byClass(f, "rep-cat-name")[0].text; }
function click(summary, fold) { summary.listeners.click(); fold.open = !fold.open; }   // the browser flips open after the click handler ran
"""


def run(body):
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    functions = "\n".join(tmp.source(SUPER, name) for name in PAGE_FUNCTIONS)
    program = tmp.STUBS + EXTRA + "\n" + functions + "\n" + incident_view.SCRIPT + "\n(async function () {\n" + body + "\n})().then(function (out) { console.log(JSON.stringify(out)); });"
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError("node failed: " + done.stderr[-1500:])
    return json.loads(done.stdout)


def report(fid, playout, cause, done=None, endpoint=None, **more):
    base = {"fid": fid, "playout": playout, "endpoint": endpoint or playout, "cause": cause, "latest_cause": cause, "red_at": "2026-11-22T13:21:00+00:00", "last_alarm_at": "2026-11-22T13:21:00+00:00",
            "alarms": 1, "clips": [], "on_shift": ["Ada"], "assigned": ["Ada"], "on_it": [], "done": done}
    base.update(more)
    return base


DONE = {"by": "Ada", "at": "2026-11-22T13:33:00+00:00", "after_s": 720, "note": "kicked the cable", "cause": "Network or connection problem", "fix": "Fixed the network or cable connection"}


class CategoryTests(unittest.TestCase):
    CASES = [
        ("Player Not Running", "Player down"), ("Engine Halted", "Player down"), ("Launcher Missing", "Player down"), ("Process Missing", "Player down"),
        ("Heartbeat Missing", "Machine not reporting"), ("Heartbeat Timeout > 30s", "Machine not reporting"),
        ("Paused/Frozen > 60s", "Frozen or paused picture"), ("Freeze Detected", "Frozen or paused picture"), ("Playout Paused", "Frozen or paused picture"),
        ("Black Detected", "Black picture"), ("Black Frame > 10s", "Black picture"),
        ("Silence Detected", "Silence"),
        ("Off Air", "Dead air or off air"), ("Off-Air Status", "Dead air or off air"), ("Dead Air < 10s", "Dead air or off air"),
        ("No Item Playing > 300s", "Nothing playing"),
        ("Something Nobody Planned For", "Other"), ("", "Other"),
    ]

    def test_the_real_causes_the_system_produces_land_where_a_person_would_look_for_them(self):
        checks = [{"cause": cause} for cause, _ in self.CASES]
        out = run(f"return {json.dumps(checks)}.map(repCategoryOf);")
        self.assertEqual(out, [label for _, label in self.CASES])

    def test_the_zixi_and_site_c_streams_are_one_category_whatever_words_their_cause_uses(self):
        out = run("""return [repCategoryOf({endpoint: "SITE_C-5004", playout: "Zixi Feed backup stream (UDP 5004)", cause: "Player Not Running"}),
                             repCategoryOf({endpoint: "MAIN-USA", playout: "Zixi Feed main stream", cause: "Heartbeat Missing"}),
                             repCategoryOf({endpoint: "MAIN-USA", playout: "MAIN-USA", cause: "Player Not Running"})];""")
        self.assertEqual(out, ["Zixi or Site C feed", "Zixi or Site C feed", "Player down"])

    def test_a_report_with_missing_words_never_crashes_and_is_other(self):
        self.assertEqual(run("return [repCategoryOf({}), repCategoryOf({cause: null, endpoint: null, playout: null})];"), ["Other", "Other"])


class GroupTests(unittest.TestCase):
    REPORTS = [report("a", "MAIN-USA", "Player Not Running"), report("b", "SITE-A", "Player Not Running", DONE), report("c", "SITE-B", "Paused/Frozen > 60s", DONE),
               report("d", "MAIN-USA", "Black Detected"), report("e", "SITE-B", "Paused/Frozen > 60s"), report("f", "SITE-A", "Paused/Frozen > 60s", DONE), report("g", "BACKUP-USA", "Heartbeat Missing", DONE)]

    def groups(self, reports=None):
        return run(f"return repGroup({json.dumps(reports if reports is not None else self.REPORTS)}).map(function (g) {{ return {{label: g.label, n: g.items.length, open: g.open, done: g.done, ids: g.items.map(function (r) {{ return r.fid; }})}}; }});")

    def test_every_incident_is_in_exactly_one_group_and_none_is_lost(self):
        groups = self.groups()
        ids = sorted(i for group in groups for i in group["ids"])
        self.assertEqual(ids, sorted(r["fid"] for r in self.REPORTS))
        self.assertEqual(sum(group["n"] for group in groups), len(self.REPORTS))

    def test_the_biggest_category_comes_first_and_ties_are_alphabetical(self):
        groups = self.groups()
        self.assertEqual([group["label"] for group in groups], ["Frozen or paused picture", "Player down", "Black picture", "Machine not reporting"])
        self.assertEqual([group["n"] for group in groups], [3, 2, 1, 1])

    def test_each_group_counts_how_many_are_open_and_how_many_are_done(self):
        by = {group["label"]: group for group in self.groups()}
        self.assertEqual((by["Frozen or paused picture"]["open"], by["Frozen or paused picture"]["done"]), (1, 2))
        self.assertEqual((by["Player down"]["open"], by["Player down"]["done"]), (1, 1))
        self.assertEqual((by["Black picture"]["open"], by["Black picture"]["done"]), (1, 0))

    def test_the_order_inside_a_group_is_the_order_the_server_sent(self):
        by = {group["label"]: group for group in self.groups()}
        self.assertEqual(by["Frozen or paused picture"]["ids"], ["c", "e", "f"])

    def test_no_reports_gives_no_groups(self):
        self.assertEqual(self.groups([]), [])


class DrawingTests(unittest.TestCase):
    REPORTS = GroupTests.REPORTS

    def draw(self, body, reports=None):
        return run(f"renderIncidentGroups({json.dumps(reports if reports is not None else self.REPORTS)});\n" + body)

    def test_one_bar_per_category_with_a_label_a_screen_reader_can_use(self):
        out = self.draw("""return nodes["rep-cats"].children.map(function (row) { var track = row.children[1]; return {name: row.children[0].text, label: track.attrs["aria-label"], role: track.attrs.role, width: track.children[0].style.width, value: flat(row.children[2])}; });""")
        self.assertEqual([row["name"] for row in out], ["Frozen or paused picture", "Player down", "Black picture", "Machine not reporting"])
        self.assertEqual((out[0]["label"], out[0]["role"], out[0]["value"]), ("Frozen or paused picture: 3 incidents, 1 open", "img", "3 1 open"))
        self.assertEqual(out[3]["label"], "Machine not reporting: 1 incident, all done")
        self.assertEqual({row["role"] for row in out}, {"img"})
        widths = [float(row["width"].rstrip("%")) for row in out]
        self.assertEqual(widths[0], 100.0)
        self.assertEqual(widths, sorted(widths, reverse=True))

    def test_a_category_opens_by_itself_only_when_it_holds_an_open_incident(self):
        reports = [report("a", "MAIN-USA", "Player Not Running", DONE), report("b", "SITE-A", "Black Detected")]
        out = self.draw("return folds().map(function (f) { return [foldName(f), f.open]; });", reports)
        self.assertEqual(sorted(out), [["Black picture", True], ["Player down", False]])

    def test_the_fold_title_says_how_many_and_how_many_are_open(self):
        out = self.draw("return folds().map(function (f) { return flat(f.children[0]); });")
        self.assertEqual(out[0], "Frozen or paused picture 3 incidents 1 OPEN")
        self.assertEqual(out[3], "Machine not reporting 1 incident")

    def test_a_category_the_person_closed_stays_closed_and_one_they_opened_stays_open_after_a_redraw(self):
        reports = [report("a", "MAIN-USA", "Player Not Running", DONE), report("b", "SITE-A", "Black Detected")]
        out = self.draw("""var black = folds().filter(function (f) { return foldName(f) === "Black picture"; })[0]; var player = folds().filter(function (f) { return foldName(f) === "Player down"; })[0];
            click(black.children[0], black); click(player.children[0], player);
            renderIncidentGroups(""" + json.dumps(reports) + """);
            return folds().map(function (f) { return [foldName(f), f.open]; });""", reports)
        self.assertEqual(sorted(out), [["Black picture", False], ["Player down", True]])

    def test_an_incident_is_a_short_card_with_its_status_playout_time_cause_and_who_finished_it(self):
        reports = [report("a", "MAIN-USA", "Player Not Running", DONE)]
        out = self.draw("""var item = byClass(folds()[0], "rep-item")[0]; return {head: flat(item.children[0]), lines: byClass(item, "rep-item-line").map(flat)};""", reports)
        self.assertTrue(out["head"].startswith("DONE MAIN-USA "), out["head"])
        self.assertIn("New York", out["head"])
        self.assertTrue(out["lines"][0].startswith("Player Not Running - lasted "), out["lines"][0])
        self.assertEqual(out["lines"][1], "Finished by Ada. Cause found: Network or connection problem")

    def test_an_open_incident_says_open_and_has_no_finished_line(self):
        out = self.draw("""var item = byClass(folds()[0], "rep-item")[0]; return {head: flat(item.children[0]), lines: byClass(item, "rep-item-line").map(flat)};""", [report("a", "MAIN-USA", "Player Not Running")])
        self.assertTrue(out["head"].startswith("OPEN MAIN-USA "), out["head"])
        self.assertEqual(out["lines"], ["Player Not Running"])

    def test_a_finish_with_no_cause_found_does_not_print_a_made_up_one(self):
        old = {**DONE, "cause": None, "fix": None, "note": ""}
        out = self.draw("""var item = byClass(folds()[0], "rep-item")[0]; return byClass(item, "rep-item-line").map(flat);""", [report("a", "MAIN-USA", "Player Not Running", old)])
        self.assertEqual(out[1], "Finished by Ada.")

    def test_every_fact_the_old_detail_row_showed_is_still_under_details(self):
        out = self.draw("""var item = byClass(folds()[0], "rep-item")[0]; var more = byClass(item, "rep-more")[0]; var dl = more.children[1];
            return {summary: more.children[0].text, open: more.open, terms: dl.children.filter(function (c) { return c.tag === "dt"; }).map(function (c) { return c.text; })};""", [report("a", "MAIN-USA", "Player Not Running", DONE)])
        self.assertEqual(out["summary"], "Details")
        self.assertFalse(out["open"])
        self.assertEqual(out["terms"], ["What went red", "Clip playing", "Went red", "On shift when it went red", "Held by", "On it", "Finished", "Cause found", "What they did", "What they wrote"])

    def test_opened_details_stay_open_when_the_list_is_redrawn(self):
        reports = [report("a", "MAIN-USA", "Player Not Running", DONE)]
        out = self.draw("""var more = byClass(folds()[0], "rep-more")[0]; click(more.children[0], more);
            renderIncidentGroups(""" + json.dumps(reports) + """); return byClass(folds()[0], "rep-more")[0].open;""", reports)
        self.assertTrue(out)

    def test_nothing_in_the_list_draws_nothing(self):
        self.assertEqual(self.draw('return [nodes["rep-cats"].children.length, nodes["rep-groups"].children.length];', []), [0, 0])

    def test_a_cause_or_name_that_looks_like_markup_is_shown_as_plain_text(self):
        out = self.draw("""return flat(folds()[0]);""", [report("a", "<b>MAIN</b>", "<img src=x onerror=alert(1)>")])
        self.assertIn("<b>MAIN</b>", out)
        self.assertIn("<img src=x onerror=alert(1)>", out)
        for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, incident_view.SCRIPT)


class PageTests(unittest.TestCase):
    def test_both_the_super_users_and_the_admins_page_carry_the_component_and_call_it(self):
        for label, page in (("super", SUPER), ("admin", ADMIN)):
            with self.subTest(page=label):
                self.assertIn(incident_view.SCRIPT.strip(), page)
                self.assertIn(incident_view.STYLE.strip(), page)
                self.assertNotIn("__INCIDENT_SCRIPT__", page)
                self.assertIn("renderIncidentGroups(data.reports);", tmp.source(page, "renderReports"))

    def test_the_ten_column_table_is_gone_and_the_two_new_places_are_there(self):
        for label, page in (("super", SUPER), ("admin", ADMIN)):
            with self.subTest(page=label):
                self.assertNotIn('id="rep-list"', page)
                self.assertNotIn('table class="tbl wide"', page)
                self.assertIn('id="rep-cats"', page)
                self.assertIn('id="rep-groups"', page)

    def test_the_summary_still_counts_the_incidents(self):
        self.assertIn('document.getElementById("rep-sum-list").textContent = data.total ? mxCountWord(data.total, "incident", "incidents") : "";', tmp.source(SUPER, "renderReports"))

    def test_on_a_phone_each_category_bar_is_two_lines_not_three(self):
        for rule in ("#rep-cats .bar-row { grid-template-columns:1fr auto;", "#rep-cats .bar-track { grid-column:1 / -1; grid-row:2; }", "#rep-cats .bar-val { grid-column:2; grid-row:1;"):
            with self.subTest(rule=rule):
                self.assertIn(rule, incident_view.STYLE)

    def test_the_style_only_uses_colours_both_pages_define(self):
        used = set(re.findall(r"var\((--[a-z-]+)\)", incident_view.STYLE))
        for label, page in (("super", SUPER), ("admin", ADMIN)):
            for name in used:
                with self.subTest(page=label, colour=name):
                    self.assertIn(name + ":", page)

    def test_the_pages_are_still_ascii_and_compile(self):
        for label, page in (("super", SUPER), ("admin", ADMIN)):
            with self.subTest(page=label):
                self.assertTrue(page.isascii())
                self.assertNotIn(chr(0x2014), page)
                self.assertNotIn(chr(0xA7), page)
                script = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
                done = subprocess.run([shutil.which("node"), "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=script, capture_output=True, text=True, timeout=30, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr[-600:])


if __name__ == "__main__":
    unittest.main(verbosity=1)
