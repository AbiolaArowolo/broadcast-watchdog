# File:         test_maintenance_panel.py
# Purpose:      Tests of the Maintenance card on the control page (the unpublished design notes): only the super user's page holds it (an admin's page is cut down to nothing of it), it lists the six
#               playouts with the state in words, a start asks first and sends exactly one request, an end sends one without asking, a cancelled question sends nothing, an error or a lost
#               connection is said in words and leaves the buttons usable, a second press while one is working is ignored, and everything is written as text, never as markup.
# Inputs:       The control page text (super user and admin versions); Node runs the page's own functions (cut out of the page, not copied) against a small stand-in for the page.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/control_access.py; Node.
"""Run: python ops/test_maintenance_panel.py"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core-listener"))
from app import control_access  # noqa: E402

SUPER = control_access.panel_page()
ADMIN = control_access.panel_page(admin_name="Sam")

ROWS = [
    {"endpoint_id": "SITE-A", "name": "SITE-A", "on": False, "since": None, "by": None},
    {"endpoint_id": "SITE-B", "name": "SITE-B", "on": False, "since": None, "by": None},
    {"endpoint_id": "MAIN-USA", "name": "MAIN-USA", "on": False, "since": None, "by": None},
    {"endpoint_id": "MAIN-Caribbean", "name": "MAIN-Caribbean", "on": False, "since": None, "by": None},
    {"endpoint_id": "BACKUP-USA", "name": "BACKUP-USA", "on": False, "since": None, "by": None},
    {"endpoint_id": "BACKUP-Caribbean", "name": "BACKUP-Caribbean", "on": False, "since": None, "by": None},
]


def rows_with(**on):
    """The six rows with the named playouts in maintenance (e.g. rows_with(**{"MAIN-USA": True}))."""
    out = []
    for row in ROWS:
        row = dict(row)
        if on.get(row["endpoint_id"]):
            row.update(on=True, since="2026-11-22T10:00:00+00:00", by="the owner")
        out.append(row)
    return out


STUBS = r"""
function makeNode(tag, text, cls) {
  var node = { tag: tag, text: text === undefined ? "" : text, className: cls || "", children: [], attrs: {}, listeners: {}, disabled: false, type: "", style: {}, open: false,
    appendChild: function (kid) { this.children.push(kid); return kid; },
    setAttribute: function (name, value) { this.attrs[name] = value; },
    addEventListener: function (name, fn) { this.listeners[name] = fn; } };
  Object.defineProperty(node, "textContent", { get: function () { return this.text; }, set: function (value) { this.text = value; if (value === "") { this.children = []; } } });
  return node;
}
function el(tag, text, cls) { return makeNode(tag, text, cls); }
var nodes = { "maint-list": makeNode("ul"), "maint-count": makeNode("span"), "maint-card": makeNode("details"), "maint-msg": makeNode("p") };
var document = { getElementById: function (id) { return nodes[id]; } };
var calls = [], confirms = [], answers = [], confirmAnswer = true;
function api(path, options) {
  calls.push({ path: path, options: options || {} });
  var next = answers.shift();
  if (next === "network") { return Promise.reject(new Error("down")); }
  return Promise.resolve(next);
}
function confirm(text) { confirms.push(text); return confirmAnswer; }
function staffTime(iso) { return "T(" + iso + ")"; }
function look() { return nodes["maint-list"].children.map(function (row) { return { cls: row.className, parts: row.children.length, name: row.children[0].text, pill: row.children[1].text, pillCls: row.children[1].className, button: row.children[2].text, label: row.children[2].attrs["aria-label"], disabled: row.children[2].disabled, text: [row.children[0].text, row.children[1].text, row.children[2].text].join(" ") }; }); }
function click(index) { nodes["maint-list"].children[index].children[2].listeners.click(); }
function settle() { return new Promise(function (resolve) { setTimeout(resolve, 0); }); }
"""

NAMES = ["maintCountText", "maintConfirmText", "maintPeerText", "maintSay", "renderMaintenance", "maintPress"]


def source(page, name):
    start = page.index(f"  function {name}(")
    depth, position = 0, page.index("{", start)
    while True:
        char = page[position]
        depth += 1 if char == "{" else (-1 if char == "}" else 0)
        position += 1
        if depth == 0:
            return page[start:position]


def run(body):
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    state_line = re.search(r"^  var maintBusy = .*$", SUPER, flags=re.M).group(0)
    program = (STUBS + "\n" + state_line + "\n" + "\n".join(source(SUPER, name) for name in NAMES)
               + "\n(async function () {\n" + body + "\n})().then(function (out) { console.log(JSON.stringify(out)); });")
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError("node failed: " + done.stderr[-1500:])
    return json.loads(done.stdout)


def ok(rows, **extra):
    reply = {"ok": True, "changed": True, "peer": "updated", "rows": rows}
    reply.update(extra)
    return {"status": 200, "data": reply}


class WhoHasTheCardTests(unittest.TestCase):
    def test_the_super_users_page_holds_the_card_its_script_and_its_polling(self):
        for needle in ('id="maint-card"', 'id="maint-list"', 'id="maint-msg"', "/control/panel/maintenance", "loadMaintenance();", "function renderMaintenance("):
            with self.subTest(needle=needle):
                self.assertIn(needle, SUPER)

    def test_the_card_sits_after_the_controls_and_before_the_matrix_card(self):
        self.assertLess(SUPER.index('id="controls"'), SUPER.index('id="maint-card"'))
        self.assertLess(SUPER.index('id="maint-card"'), SUPER.index('id="mx-card"') if 'id="mx-card"' in SUPER else len(SUPER))

    def test_an_admins_page_holds_no_trace_of_it(self):
        bare = re.sub(r"<style>.*?</style>", "", ADMIN, flags=re.S)
        for needle in ("maint-card", "maint-list", "maint-msg", "/control/panel/maintenance", "renderMaintenance", "maintPress", "loadMaintenance"):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, bare)
        self.assertNotIn("maintenance", bare.lower())

    def test_both_pages_still_compile_and_hold_no_forbidden_character(self):
        for label, page in (("super", SUPER), ("admin", ADMIN)):
            with self.subTest(page=label):
                script = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
                done = subprocess.run([shutil.which("node"), "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=script, capture_output=True, text=True, timeout=30, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr[-600:])
                self.assertTrue(page.isascii())
                self.assertNotIn(chr(0x2014), page)
                self.assertNotIn(chr(0xA7), page)

    def test_the_card_script_writes_text_only_and_never_markup(self):
        text = SUPER[SUPER.index("  var maintBusy"):SUPER.index("function maintPress")]
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("insertAdjacentHTML", text)
        self.assertNotIn("document.write", text)


class WordsTests(unittest.TestCase):
    def test_the_count_in_the_title(self):
        self.assertEqual(run("return [0, 1, 3].map(maintCountText);"), ["none", "1 in maintenance", "3 in maintenance"])

    def test_a_row_holds_no_sentence_only_the_name_the_state_and_one_button(self):
        """His words (2026-11-23): "we do not need this text" (the line that said since when, for how long and by whom)."""
        out = run(f'renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); return look();')
        self.assertEqual({row["parts"] for row in out}, {3})
        self.assertEqual(out[2]["text"], "MAIN-USA IN MAINTENANCE End maintenance")
        self.assertEqual(out[0]["text"], "SITE-A WATCHED Start maintenance")
        for forbidden in ("maintInfoText", "maintLength", "maint-info", "switched on by"):                 # the one-off confirmation after a press may still say the alarms are off: that is feedback, not a sentence under every row
            self.assertNotIn(forbidden, SUPER, forbidden)

    def test_the_card_never_shows_who_even_if_the_server_were_to_send_it(self):
        rows = rows_with(**{"MAIN-USA": True})
        rows[2]["by"] = "owner@example.com"
        out = run(f"renderMaintenance({json.dumps(rows)}); return look().map(function (r) {{ return r.text; }}).join(' ');")
        self.assertNotIn("@", out)
        self.assertNotIn("owner", out)

    def test_the_question_names_the_playout_and_says_nothing_ends_it_by_itself(self):
        text = run('return maintConfirmText("MAIN-USA");')
        self.assertIn("MAIN-USA", text)
        self.assertIn("alarms, siren, e-mails and staff failures stop", text)
        self.assertIn("Nothing switches it off by itself", text)

    def test_the_other_nodes_answer_is_said_in_words(self):
        out = run('return ["updated", "not_reached", "none", undefined].map(maintPeerText);')
        self.assertEqual(out[0], "Both nodes were updated.")
        self.assertIn("not reached", out[1])
        self.assertEqual(out[2:], ["", ""])


class ListTests(unittest.TestCase):
    def test_six_rows_each_with_a_word_a_button_and_a_label_that_names_the_playout(self):
        out = run(f"renderMaintenance({json.dumps(rows_with())}); return look();")
        self.assertEqual(len(out), 6)
        for row in out:
            self.assertEqual(row["pill"], "WATCHED")
            self.assertEqual(row["button"], "Start maintenance")
            self.assertEqual(row["label"], "Start maintenance for " + row["name"])
            self.assertNotIn("is-on", row["cls"])

    def test_a_playout_in_maintenance_says_so_in_words_and_offers_the_end(self):
        out = run(f'renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); return [look()[2], nodes["maint-count"].text];')
        row, count = out
        self.assertEqual((row["pill"], row["button"], row["label"]), ("IN MAINTENANCE", "End maintenance", "End maintenance for MAIN-USA"))
        self.assertIn("is-on", row["cls"])
        self.assertIn("pill-maint", row["pillCls"])
        self.assertEqual(count, "(1 in maintenance)")

    def test_the_card_opens_once_when_something_is_already_in_maintenance_and_stays_as_the_user_left_it(self):
        out = run(f"""renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); var first = nodes["maint-card"].open;
                      nodes["maint-card"].open = false; renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); return [first, nodes["maint-card"].open];""")
        self.assertEqual(out, [True, False])

    def test_with_nothing_in_maintenance_the_card_stays_folded(self):
        self.assertEqual(run(f'renderMaintenance({json.dumps(rows_with())}); return [nodes["maint-card"].open, nodes["maint-count"].text];'), [False, "(none)"])

    def test_a_row_in_maintenance_is_water_red_glass_and_a_watched_row_is_not(self):
        rule = re.search(r"\.maint-row\.is-on \{[^}]*\}", SUPER).group(0)
        for part in ("linear-gradient(158deg, rgba(255,96,112,.36)", "box-shadow:0 14px 34px rgba(255,96,112,.2)", "inset 0 1px 0 rgba(255,228,232,.38)"):
            self.assertIn(part, rule)                                                    # the whole row is tinted, lit along its top edge and glows, like the dashboard tile
        self.assertNotRegex(rule, r"red|orange|yellow|green")
        self.assertIn("is-on", run(f'renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); return look()[2].cls;'))
        self.assertNotIn("is-on", run(f'renderMaintenance({json.dumps(rows_with())}); return look()[2].cls;'))

    def test_the_whole_card_turns_water_red_while_any_playout_is_in_maintenance_and_back_when_none_is(self):
        """His words, 2026-11-23: "make the maintenance tab the same transparent red when any maintenance is going on on any playout"."""
        out = run(f'''var card = nodes["maint-card"]; card.className = "card fold-card";
            renderMaintenance({json.dumps(rows_with())}); var none = card.className;
            renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True}))}); var one = card.className;
            renderMaintenance({json.dumps(rows_with(**{"MAIN-USA": True, "SITE-B": True}))}); var two = card.className;
            renderMaintenance({json.dumps(rows_with())}); var again = card.className; return [none, one, two, again];''')
        self.assertEqual(out, ["card fold-card", "card fold-card maint-live", "card fold-card maint-live", "card fold-card"])
        rule = re.search(r"details\.fold-card\.maint-live \{[^}]*\}", SUPER).group(0)
        for part in ("linear-gradient(158deg, rgba(255,96,112,.32)", "box-shadow:0 14px 40px rgba(255,96,112,.22)", "inset 0 1px 0 rgba(255,228,232,.38)", "border-color:rgba(255,96,112,.55)"):
            self.assertIn(part, rule)

    def test_the_red_card_rule_beats_the_shared_card_glass_that_comes_after_it(self):
        css = re.search(r"<style>.*?</style>", SUPER, flags=re.S).group(0)
        glass_card = css.index(".card {", css.index("/* panels */"))                       # the shared glass rule for every card, laid after the page's own styles
        self.assertLess(css.index("details.fold-card.maint-live {"), glass_card)           # so the red rule comes first and must win by being MORE specific (details.fold-card.maint-live against .card)
        self.assertRegex(css[glass_card:glass_card + 120], r"^\.card \{\s*border:1px solid var\(--g-edge\)")

    def test_a_name_that_looks_like_markup_is_shown_as_plain_text(self):
        rows = rows_with()
        rows[0]["name"] = "<img src=x onerror=alert(1)>"
        out = run(f"renderMaintenance({json.dumps(rows)}); return look()[0].name;")
        self.assertEqual(out, "<img src=x onerror=alert(1)>")


class PressTests(unittest.TestCase):
    def test_a_start_asks_first_then_sends_exactly_one_request_with_the_confirmation(self):
        after = rows_with(**{"MAIN-USA": True})
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push({json.dumps(ok(after))}); click(2); await settle();
                      return {{calls: calls, confirms: confirms, msg: nodes["maint-msg"].text, rows: look().map(function (r) {{ return r.pill; }})}};""")
        self.assertEqual(len(out["confirms"]), 1)
        self.assertIn("MAIN-USA", out["confirms"][0])
        self.assertEqual(len(out["calls"]), 1)
        self.assertEqual(out["calls"][0]["path"], "/control/panel/maintenance")
        self.assertEqual(out["calls"][0]["options"]["method"], "POST")
        self.assertEqual(json.loads(out["calls"][0]["options"]["body"]), {"endpoint_id": "MAIN-USA", "on": True, "confirm": True})
        self.assertEqual(out["msg"], "MAIN-USA is in maintenance. Its alarms are off. Both nodes were updated.")
        self.assertEqual(out["rows"], ["WATCHED", "WATCHED", "IN MAINTENANCE", "WATCHED", "WATCHED", "WATCHED"])

    def test_a_cancelled_question_sends_nothing_and_changes_nothing(self):
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); confirmAnswer = false; click(0); await settle();
                      return {{calls: calls.length, confirms: confirms.length, msg: nodes["maint-msg"].text, buttons: look().map(function (r) {{ return r.disabled; }})}};""")
        self.assertEqual((out["calls"], out["confirms"], out["msg"]), (0, 1, ""))
        self.assertFalse(any(out["buttons"]))

    def test_an_end_sends_one_request_without_asking(self):
        before, after = rows_with(**{"MAIN-USA": True}), rows_with()
        out = run(f"""renderMaintenance({json.dumps(before)}); answers.push({json.dumps(ok(after))}); click(2); await settle();
                      return {{calls: calls, confirms: confirms.length, msg: nodes["maint-msg"].text}};""")
        self.assertEqual(out["confirms"], 0)
        self.assertEqual(json.loads(out["calls"][0]["options"]["body"]), {"endpoint_id": "MAIN-USA", "on": False, "confirm": False})
        self.assertEqual(out["msg"], "MAIN-USA is watched again. Both nodes were updated.")

    def test_a_refusal_is_said_in_words_in_the_warning_colour_and_the_buttons_work_again(self):
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push({{status: 403, data: {{error: "the super user only"}}}}); click(1); await settle();
                      return {{msg: nodes["maint-msg"].text, colour: nodes["maint-msg"].style.color, buttons: look().map(function (r) {{ return r.disabled; }}), pills: look().map(function (r) {{ return r.pill; }})}};""")
        self.assertEqual(out["msg"], "the super user only")
        self.assertEqual(out["colour"], "var(--bad)")
        self.assertFalse(any(out["buttons"]))
        self.assertEqual(set(out["pills"]), {"WATCHED"})

    def test_a_lost_connection_is_said_and_nothing_is_left_stuck(self):
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push("network"); click(3); await settle();
                      return {{msg: nodes["maint-msg"].text, buttons: look().map(function (r) {{ return r.disabled; }})}};""")
        self.assertEqual(out["msg"], "The server could not be reached.")
        self.assertFalse(any(out["buttons"]))

    def test_the_other_node_not_being_reached_is_reported_but_the_change_stands(self):
        after = rows_with(**{"SITE-B": True})
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push({json.dumps(ok(after, peer="not_reached"))}); click(1); await settle();
                      return {{msg: nodes["maint-msg"].text, pill: look()[1].pill}};""")
        self.assertIn("SITE-B is in maintenance.", out["msg"])
        self.assertIn("The other node was not reached", out["msg"])
        self.assertEqual(out["pill"], "IN MAINTENANCE")

    def test_a_press_that_changed_nothing_says_it_was_already_like_that(self):
        after = rows_with(**{"MAIN-USA": True})
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push({json.dumps(ok(after, changed=False))}); click(2); await settle(); return nodes["maint-msg"].text;""")
        self.assertIn("It was already like that.", out)

    def test_a_second_press_while_one_is_working_is_ignored_and_every_button_is_locked(self):
        after = rows_with(**{"MAIN-USA": True})
        out = run(f"""renderMaintenance({json.dumps(rows_with())}); answers.push({json.dumps(ok(after))});
                      click(2); var lockedNow = look().map(function (r) {{ return r.disabled; }}); click(3); click(2); await settle();
                      return {{calls: calls.length, confirms: confirms.length, lockedNow: lockedNow, after: look().map(function (r) {{ return r.disabled; }})}};""")
        self.assertEqual(out["calls"], 1)
        self.assertEqual(out["confirms"], 1)
        self.assertTrue(all(out["lockedNow"]))
        self.assertFalse(any(out["after"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
