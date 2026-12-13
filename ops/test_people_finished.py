# File:         test_people_finished.py
# Purpose:      Tests of the two redesigns of 2026-11-22 on the control and staff pages: the People list is one card per person (name, username, role and state in words, then the actions) and
#               the "Finished in the last 24 hours" list is one card per failure (the playout and time, who finished it, Cause and Action as chips, the free note folded behind a Note toggle).
#               Every old button and confirmation is kept, a name or note that looks like markup is shown as plain text, and the three pages that show the finished list share ONE component.
# Inputs:       The control page text (super user and admin versions), the staff page text and the shared component; Node runs the page's own functions (cut out of the page) against a small
#               stand-in for the page.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/control_access.py, staff_pages.py, finished_view.py; ops/test_maintenance_panel.py (its page stand-in and function cutter); Node.
"""Run: python ops/test_people_finished.py"""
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
from app import finished_view, staff_pages  # noqa: E402

SUPER, ADMIN, STAFF = tmp.SUPER, tmp.ADMIN, staff_pages.staff_page("/")

EXTRA = r"""
var staffCalls = [], finOpen = {}, pplManage = {};
function staffAct(payload) { staffCalls.push(payload); }
nodes["people"] = makeNode("ul"); nodes["done"] = makeNode("div"); nodes["reset-user"] = makeNode("select"); nodes["sec-reset"] = makeNode("details"); nodes["reset-pass"] = makeNode("input");
nodes["reset-pass"].scrollIntoView = function () {}; nodes["reset-pass"].focus = function () { this.focused = true; };
function flat(n) { return [n.text].concat(n.children.map(flat)).join(" ").split(" ").filter(Boolean).join(" "); }
function buttons(n) { var out = n.tag === "button" ? [n.text] : []; n.children.forEach(function (c) { out = out.concat(buttons(c)); }); return out; }
function press(card, label) { var found = null; (function walk(n) { if (n.tag === "button" && n.text === label && !found) { found = n; } n.children.forEach(walk); })(card); found.listeners.click(); }
function timeText(iso) { return "T(" + iso + ")"; }
function byYou(by) { return by === "super" ? "you" : by; }
"""


def run(names, body, page=SUPER):
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    sources = "\n".join(tmp.source(page, name) for name in names)
    program = tmp.STUBS + EXTRA + "\n" + sources + "\n(async function () {\n" + body + "\n})().then(function (out) { console.log(JSON.stringify(out)); });"
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError("node failed: " + done.stderr[-1500:])
    return json.loads(done.stdout)


PEOPLE = [
    {"username": "ada", "display": "Ada", "active": True, "role": "staff", "on_shift": True},
    {"username": "bob", "display": "Bob", "active": True, "role": "admin", "on_shift": False},
    {"username": "cy", "display": "Cy", "active": False, "role": "staff", "on_shift": False},
    {"username": "dee", "display": "Dee", "active": True, "role": "staff", "on_shift": False},
]
PEOPLE_FNS = ["pplPill", "renderPeople"]
DONE_FNS = ["finChip", "renderFinished"]

DONE = {"fid": "d1", "display": "MAIN-USA", "done_by": "Ada", "done_at": "2026-11-22T10:30:00+00:00", "note": "kicked the cable back in", "cause": "Network or connection problem", "fix": "Fixed the network or cable connection"}


class PeopleCardTests(unittest.TestCase):
    """The Staff cards (his words, 2026-11-23: "too noisy, no style, it should be staff not people"): quiet glass cards, one visible action, the rest behind Manage."""

    def cards(self, people=PEOPLE):
        return run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(people)}}});
            return nodes["people"].children.map(function (c) {{ return {{text: flat(c), buttons: buttons(c), cls: c.className, parts: c.children.map(function (p) {{ return p.className; }})}}; }});""")

    def test_it_is_a_list_with_one_card_per_person_and_no_table_is_left(self):
        self.assertEqual(len(self.cards()), 4)
        people_part = SUPER[SUPER.index('id="sec-people"'):SUPER.index('id="sec-add"')]
        self.assertNotIn("<table", people_part)
        self.assertIn('<ul class="ppl-list" id="people">', people_part)

    def test_the_section_says_staff_not_people_everywhere_a_person_reads_it(self):
        self.assertIn('<summary id="sum-people">Staff</summary>', SUPER)
        self.assertIn("<summary>Add a staff member</summary>", SUPER)
        self.assertIn('class="small">Add staff member</button>', SUPER)
        self.assertEqual(run(["peopleSummary"], f"return peopleSummary({json.dumps(PEOPLE)});"), "Staff: 3 active, 1 on shift")
        for old in ("People:", "Add a person", "Add person"):
            self.assertNotIn(old, SUPER, old)

    def test_a_card_is_an_initial_the_name_and_username_and_only_the_tags_worth_saying(self):
        cards = self.cards()
        self.assertTrue(cards[0]["text"].startswith("A Ada ada ON SHIFT"), cards[0]["text"])               # on shift: said
        self.assertTrue(cards[1]["text"].startswith("B Bob bob ADMIN"), cards[1]["text"])                  # an admin: said
        self.assertTrue(cards[2]["text"].startswith("C Cy cy DISABLED"), cards[2]["text"])                 # disabled: said
        self.assertTrue(cards[3]["text"].startswith("D Dee dee Start shift"), cards[3]["text"])            # an ordinary active staff member says nothing at all
        self.assertNotIn("ppl-tags", cards[3]["parts"][1] if len(cards[3]["parts"]) > 1 else "")
        for word in ("STAFF", "ACTIVE"):
            self.assertNotIn(word, " ".join(card["text"] for card in cards), word)                          # the two words that were on every card are gone: that was the noise

    def test_the_initial_is_decorative_and_the_card_classes_say_who_is_on_shift_an_admin_or_disabled(self):
        out = run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(PEOPLE)}}}); var c = nodes["people"].children; return {{hidden: c[0].children[0].attrs["aria-hidden"], cls: c.map(function (x) {{ return x.className; }})}};""")
        self.assertEqual(out["hidden"], "true")
        self.assertEqual(out["cls"], ["ppl-card is-on", "ppl-card is-admin", "ppl-card is-off", "ppl-card"])

    def test_each_kind_of_person_gets_the_actions_the_table_had_with_only_start_shift_and_manage_in_view(self):
        cards = self.cards()
        self.assertEqual(cards[0]["buttons"], ["Manage", "Make admin", "Set password", "Disable", "Delete"])                       # on shift: no Start shift
        self.assertEqual(cards[1]["buttons"], ["Start shift", "Manage", "Make staff", "Set password", "Disable", "Delete"])          # an admin offers Make staff
        self.assertEqual(cards[2]["buttons"], ["Manage", "Delete"])                                                                 # a disabled person can only be deleted
        self.assertEqual(cards[3]["buttons"], ["Start shift", "Manage", "Make admin", "Set password", "Disable", "Delete"])

    def test_manage_starts_closed_announces_its_state_and_names_the_person(self):
        out = run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(PEOPLE)}}}); var card = nodes["people"].children[3]; var side = card.children[2], actions = card.children[3];
            var manage = side.children.filter(function (b) {{ return b.text === "Manage"; }})[0];
            var before = [actions.hidden, manage.attrs["aria-expanded"]]; manage.listeners.click(); var after = [actions.hidden, manage.attrs["aria-expanded"]]; manage.listeners.click();
            return {{before: before, after: after, again: [actions.hidden, manage.attrs["aria-expanded"]], label: manage.attrs["aria-label"]}};""")
        self.assertEqual(out["before"], [True, "false"])
        self.assertEqual(out["after"], [False, "true"])
        self.assertEqual(out["again"], [True, "false"])
        self.assertEqual(out["label"], "Manage Dee")

    def test_an_opened_manage_stays_open_when_the_list_is_redrawn_and_unchanged_data_draws_nothing(self):
        changed = [{**PEOPLE[3], "display": "Dee Two"}] + PEOPLE[:3]
        out = run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(PEOPLE)}}}); var list = nodes["people"].children[0].parent = nodes["people"];
            var dee = nodes["people"].children[3]; dee.children[2].children.filter(function (b) {{ return b.text === "Manage"; }})[0].listeners.click();
            nodes["people"].children[0].marker = "same list";
            renderPeople({{people: {json.dumps(PEOPLE)}}}); var kept = nodes["people"].children[0].marker === "same list";
            renderPeople({{people: {json.dumps(changed)}}});
            var again = nodes["people"].children.filter(function (c) {{ return flat(c).indexOf("Dee Two") !== -1; }})[0];
            return {{kept: kept, stillOpen: again.children[3].hidden === false, othersClosed: nodes["people"].children.filter(function (c) {{ return flat(c).indexOf("Dee Two") === -1; }}).every(function (c) {{ return c.children[3].hidden === true; }})}};""")
        self.assertEqual(out, {"kept": True, "stillOpen": True, "othersClosed": True})

    def test_start_shift_sends_at_once_and_the_risky_ones_ask_first(self):
        out = run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(PEOPLE)}}}); var cards = nodes["people"].children;
            press(cards[3], "Start shift"); var afterStart = [staffCalls.length, confirms.length];
            press(cards[3], "Make admin"); press(cards[3], "Disable"); press(cards[3], "Delete"); press(cards[1], "Make staff");
            return {{afterStart: afterStart, calls: staffCalls, asked: confirms.length}};""")
        self.assertEqual(out["afterStart"], [1, 0])
        self.assertEqual([call["action"] for call in out["calls"]], ["start_shift", "make_admin", "disable_person", "delete_person", "make_staff"])
        self.assertEqual(out["asked"], 4)
        self.assertEqual({call["username"] for call in out["calls"][:4]}, {"dee"})

    def test_a_cancelled_question_sends_nothing(self):
        out = run(PEOPLE_FNS, f"""confirmAnswer = false; renderPeople({{people: {json.dumps(PEOPLE)}}}); var card = nodes["people"].children[3];
            press(card, "Make admin"); press(card, "Disable"); press(card, "Delete"); return {{calls: staffCalls.length, asked: confirms.length}};""")
        self.assertEqual(out, {"calls": 0, "asked": 3})

    def test_set_password_opens_the_reset_section_with_this_person_picked(self):
        out = run(PEOPLE_FNS, f"""renderPeople({{people: {json.dumps(PEOPLE)}}}); press(nodes["people"].children[3], "Set password");
            return {{who: nodes["reset-user"].value, open: nodes["sec-reset"].open, focused: nodes["reset-pass"].focused === true}};""")
        self.assertEqual(out, {"who": "dee", "open": True, "focused": True})

    def test_a_name_that_looks_like_markup_is_plain_text_and_gives_a_plain_initial(self):
        people = [{"username": "x", "display": "<img src=x onerror=alert(1)>", "active": True, "role": "staff", "on_shift": False}]
        card = self.cards(people)[0]["text"]
        self.assertIn("<img src=x onerror=alert(1)>", card)
        self.assertTrue(card.startswith("< "), card)                                                          # the initial is just the first character, as text
        body = tmp.source(SUPER, "pplPill") + tmp.source(SUPER, "renderPeople")
        for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, body)

    def test_the_hidden_actions_really_are_hidden_because_the_flex_rule_would_otherwise_override_it(self):
        self.assertIn(".ppl-actions[hidden] { display:none; }", SUPER)
        rule = re.search(r"\.ppl-card\.is-on \{[^}]*\}", SUPER).group(0)
        self.assertIn("rgba(61,220,151", rule)                                                                 # an on-shift card is green glass, lit along its top edge

    def test_the_admin_page_holds_no_staff_list_at_all(self):
        bare = re.sub(r"<style>.*?</style>", "", ADMIN, flags=re.S)
        for needle in ('id="people"', "renderPeople", "pplPill", "ppl-list", "ppl-card"):
            self.assertNotIn(needle, bare, needle)
        self.assertNotIn(".ppl-card", re.search(r"<style>.*?</style>", ADMIN, flags=re.S).group(0))             # nor its style: an admin never sees it


class LayoutFixTests(unittest.TestCase):
    """His screenshots of 2026-11-23: Finish shift sat off centre in its chip, and People was not well formed on a phone or on a wide screen."""

    def test_a_button_inside_a_chip_has_no_margin_of_its_own_so_the_chip_is_not_lopsided(self):
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            with self.subTest(page=label):
                self.assertIn(".chip button.small { margin:0; }", page)
                self.assertLess(page.index("button.small { min-height:44px; padding:6px 14px; font-size:.9rem; margin:0 8px 8px 0; }"), page.index(".chip button.small { margin:0; }"))

    def test_the_finish_shift_button_never_breaks_its_words_and_on_a_phone_takes_a_full_row_in_its_chip(self):
        for rule in (".chip button.small { white-space:nowrap; }", "#roster .chip { display:flex; flex-wrap:wrap;", "#roster .chip button.small { flex:1 1 100%; }"):
            with self.subTest(rule=rule):
                self.assertIn(rule, SUPER)
        phone = SUPER[SUPER.index("The On shift chip"):]
        self.assertLess(phone.index("@media (max-width:640px)"), phone.index("#roster .chip { display:flex;"))     # the card layout is inside the phone rule, so a desktop chip stays one slim pill

    def test_every_style_block_has_balanced_comments_and_braces_so_one_slip_cannot_swallow_the_next_rule(self):
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            with self.subTest(page=label):
                for block in re.findall(r"<style>(.*?)</style>", page, flags=re.S):
                    self.assertEqual(block.count("/*"), block.count("*/"))
                    self.assertEqual(block.count("{"), block.count("}"))

    def test_the_people_cards_sit_two_or_three_across_on_a_wide_screen_and_one_on_a_phone(self):
        rule = re.search(r"\.ppl-list \{[^}]*\}", SUPER).group(0)
        self.assertIn("display:grid", rule)
        self.assertIn("grid-template-columns:repeat(auto-fill, minmax(min(100%, 24rem), 1fr))", rule)      # min(100%, ...) so a phone narrower than 24rem still gets one full-width column


class FinishedCardTests(unittest.TestCase):
    def render(self, items, by="byYou"):
        return run(DONE_FNS, f"""renderFinished(nodes["done"], {json.dumps(items)}, timeText, {by});
            var list = nodes["done"].children[0]; return list && list.className === "fin-list" ? {{cls: list.className, cards: list.children.map(function (c) {{ return {{text: flat(c), parts: c.children.map(function (p) {{ return p.className; }}), tickHidden: c.children[0].attrs["aria-hidden"]}}; }})}} : {{empty: flat(nodes["done"])}};""")

    def test_nothing_finished_says_so(self):
        self.assertEqual(self.render([]), {"empty": "Nothing finished in the last day."})

    def test_a_card_has_a_tick_the_playout_and_time_who_the_two_chips_and_a_folded_note(self):
        out = self.render([DONE])
        self.assertEqual(out["cls"], "fin-list")
        card = out["cards"][0]
        self.assertEqual(card["parts"], ["fin-tick", "fin-head", "fin-by", "fin-chips", "fin-note"])
        self.assertEqual(card["tickHidden"], "true")
        self.assertEqual(card["text"], "MAIN-USA T(2026-11-22T10:30:00+00:00) Finished by Ada Cause Network or connection problem Action Fixed the network or cable connection Note kicked the cable back in")

    def test_the_note_is_inside_the_toggle_and_nowhere_else(self):
        out = run(DONE_FNS, f"""renderFinished(nodes["done"], [{json.dumps(DONE)}], timeText, byYou); var card = nodes["done"].children[0].children[0];
            var note = card.children.filter(function (c) {{ return c.className === "fin-note"; }})[0];
            return {{tag: note.tag, summary: note.children[0].tag + ":" + note.children[0].text, body: note.children[1].text, outside: flat(card.children[1]) + " " + flat(card.children[2]) + " " + flat(card.children[3])}};""")
        self.assertEqual((out["tag"], out["summary"], out["body"]), ("details", "summary:Note", "kicked the cable back in"))
        self.assertNotIn("kicked", out["outside"])

    def test_an_old_finish_with_no_answers_says_so_and_has_no_note_toggle(self):
        old = {**DONE, "cause": None, "fix": None, "note": ""}
        card = self.render([old])["cards"][0]
        self.assertIn("No cause or action recorded", card["text"])
        self.assertNotIn("fin-note", card["parts"])

    def test_only_the_answers_that_exist_are_shown(self):
        card = self.render([{**DONE, "fix": None, "note": ""}])["cards"][0]
        self.assertIn("Cause Network or connection problem", card["text"])
        self.assertNotIn("Action", card["text"])
        self.assertNotIn("No cause or action", card["text"])

    def test_who_finished_it_is_worded_for_the_page_it_is_on(self):
        self.assertIn("Finished by you", self.render([{**DONE, "done_by": "super"}])["cards"][0]["text"])
        self.assertIn("Finished by the super user", self.render([{**DONE, "done_by": "super"}], by='function (b) { return b === "super" ? "the super user" : b; }')["cards"][0]["text"])
        self.assertIn("Finished by Ada", self.render([DONE])["cards"][0]["text"])

    def test_a_long_note_does_not_lengthen_the_card_line(self):
        long_note = "word " * 400
        card = self.render([{**DONE, "note": long_note}])["cards"][0]
        self.assertEqual(card["parts"].count("fin-note"), 1)
        self.assertLess(len(card["text"].split("Note")[0]), 200)                                    # everything before the toggle stays short however long the note is

    def test_a_note_someone_opened_stays_open_when_the_list_refreshes_with_new_items(self):
        other = {**DONE, "fid": "d2", "display": "SITE-B", "note": "second"}
        out = run(DONE_FNS, f"""renderFinished(nodes["done"], [{json.dumps(DONE)}], timeText, byYou);
            function noteOf(index) {{ return nodes["done"].children[0].children[index].children.filter(function (c) {{ return c.className === "fin-note"; }})[0]; }}
            var first = noteOf(0); first.open = true; first.listeners.toggle();
            renderFinished(nodes["done"], [{json.dumps(other)}, {json.dumps(DONE)}], timeText, byYou);
            return [noteOf(0).open, noteOf(1).open];""")
        self.assertEqual(out, [False, True])                                                          # the new card is folded, the one being read is still open

    def test_a_note_someone_closed_stays_closed(self):
        other = {**DONE, "fid": "d2", "note": "second"}
        out = run(DONE_FNS, f"""renderFinished(nodes["done"], [{json.dumps(DONE)}], timeText, byYou);
            function noteOf() {{ return nodes["done"].children[0].children[0].children.filter(function (c) {{ return c.className === "fin-note"; }})[0]; }}
            noteOf().open = true; noteOf().listeners.toggle(); noteOf().open = false; noteOf().listeners.toggle();
            renderFinished(nodes["done"], [{json.dumps(DONE)}, {json.dumps(other)}], timeText, byYou); return noteOf().open;""")
        self.assertFalse(out)

    def test_a_refresh_that_brings_nothing_new_draws_nothing(self):
        out = run(DONE_FNS, f"""renderFinished(nodes["done"], [{json.dumps(DONE)}], timeText, byYou);
            var before = nodes["done"].children[0]; before.marker = "same list";
            renderFinished(nodes["done"], [{json.dumps(DONE)}], timeText, byYou);
            var kept = nodes["done"].children[0].marker === "same list";
            renderFinished(nodes["done"], [{json.dumps({**DONE, "note": "changed"})}], timeText, byYou);
            return [kept, nodes["done"].children[0].marker === undefined];""")
        self.assertEqual(out, [True, True])                                                           # unchanged data keeps the very same list; changed data is redrawn

    def test_a_chip_keeps_its_label_beside_its_value_so_a_long_answer_wraps_inside_the_chip(self):
        for rule in (".fin-chip { display:inline-flex; flex-wrap:nowrap;", ".fin-chip small { flex:none;", ".fin-chip > span { min-width:0; overflow-wrap:anywhere; }"):
            with self.subTest(rule=rule):
                self.assertIn(rule, finished_view.STYLE)

    def test_markup_in_a_note_a_name_or_an_answer_is_plain_text_and_the_script_writes_no_markup(self):
        bad = {**DONE, "display": "<b>x</b>", "note": "<script>alert(1)</script>", "cause": "<i>c</i>"}
        text = self.render([bad])["cards"][0]["text"]
        for piece in ("<b>x</b>", "<script>alert(1)</script>", "<i>c</i>"):
            self.assertIn(piece, text)
        for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, finished_view.SCRIPT)


class OneComponentTests(unittest.TestCase):
    def test_all_three_pages_carry_the_same_script_and_style(self):
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            with self.subTest(page=label):
                self.assertIn(finished_view.SCRIPT.strip(), page)
                self.assertIn(finished_view.STYLE.strip(), page)
                self.assertNotIn("__FINISHED_SCRIPT__", page)

    def test_the_style_only_uses_colours_every_one_of_the_pages_defines(self):
        used = set(re.findall(r"var\((--[a-z-]+)\)", finished_view.STYLE))
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            for name in used:
                with self.subTest(page=label, colour=name):
                    self.assertIn(name + ":", page)

    def test_the_old_sentence_format_is_gone_from_every_page(self):
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            with self.subTest(page=label):
                self.assertNotIn('"Cause: "', page)
                self.assertNotIn('", finished "', page)

    def test_each_page_words_the_finisher_for_itself(self):
        self.assertIn('renderFinished(document.getElementById("done"), view.done, staffTime, function (by) { return by === "super" ? "you" : by; })', SUPER)
        self.assertIn('renderFinished(document.getElementById("done"), view.done, staffTime, function (by) { return by === "super" ? "the super user" : by; })', ADMIN)
        self.assertIn('renderFinished($("done"), items, clock, function (by) { return by === "super" ? "the super user" : by; })', STAFF)

    def test_the_pages_are_still_ascii_and_compile(self):
        for label, page in (("super", SUPER), ("admin", ADMIN), ("staff", STAFF)):
            with self.subTest(page=label):
                self.assertTrue(page.isascii())
                self.assertNotIn(chr(0x2014), page)
                self.assertNotIn(chr(0xA7), page)
                script = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
                done = subprocess.run([shutil.which("node"), "-e", "new (require('vm').Script)(require('fs').readFileSync(0, 'utf8'))"], input=script, capture_output=True, text=True, timeout=30, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr[-600:])


if __name__ == "__main__":
    unittest.main(verbosity=1)
