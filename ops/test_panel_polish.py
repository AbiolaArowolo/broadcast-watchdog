# File:         test_panel_polish.py
# Purpose:      Tests of the five small fixes he asked for on 2026-11-17: the phone no longer scrolls sideways, the two node cards fold into one line, every password is typed twice,
#               the super user can set a password for anyone (an admin needs a long one) from the people table, and the plain sign-in link is a quiet "Support" link at the foot of
#               the dashboard.
# Inputs:       None (the page texts, a throwaway database, made-up requests, Node for the page scripts). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app (control_access.py, matrix_pages.py, staff_pages.py, main.py); ops/test_admin_wiring.py, ops/test_staff_critical.py, ops/test_staff_pages.py (helpers).
"""Run: python ops/test_panel_polish.py

Plain words, one part per request of his:
1. The control page scrolled sideways on a phone. Cause (found in a real browser at 375 px): the hidden screen-reader label inside a table is positioned absolutely, its scroll box was
   not a positioning parent, so the label escaped the box and widened the whole page to 512 px. Every scroll box around a table is now a positioning parent.
2. The two node cards took two screens on a phone and did nothing. They are now one folded card whose one line says which node is online; the old tiles are inside it.
3. A password is typed twice (add a person, reset, change my own). A pair that differs is refused on the page and nothing is sent.
4. The super user sets a password from the people table for anyone, including an admin. A password for an ADMIN must be at least 12 characters, because an admin signs in from
   outside the office and a short one would simply never work.
5. The plain "Sign in" link is gone from the dashboard toolbar. A visitor sees the staff address there, and a small "Support" link at the very foot of the page.
6. The sign-in page (what a log out lands on) has a "Back to the dashboard" button under the card, not only the staff address.
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_admin_wiring as taw  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

listener, access, staff = taw.listener, taw.access, taw.staff
PANEL = tsc.PANEL
ADMIN_PANEL = access.panel_page(admin_name="Ada Obi")
STAFF_PAGE = tsc.STAFF_PAGE
matrix_pages = sys.modules["app.matrix_pages"] if "app.matrix_pages" in sys.modules else __import__("app.matrix_pages", fromlist=["x"])


def css_rules(text):
    """[(selector, declarations with no spaces)] for every {...} block in a page's style."""
    return [(found.group(1).strip(), re.sub(r"\s+", "", found.group(2))) for found in re.finditer(r"([^{}]+)\{([^{}]*)\}", text)]


# ---- 1. The phone ---------------------------------------------------------------------------------------------------------------------------------
class PhoneFitTests(unittest.TestCase):
    def scroll_boxes(self, text):
        return [(selector, rule) for selector, rule in css_rules(text) if re.search(r"\.(mx-wrap|tbl-wrap)\b", selector) and "overflow-x:auto" in rule]

    def test_every_scroll_box_around_a_table_is_its_own_positioning_parent(self):
        # Without position:relative the absolutely placed .sr label inside the table is NOT clipped by the box, and the whole page grows sideways (512 px wide on a 375 px phone).
        seen = 0
        for name, page in (("super page", PANEL), ("admin page", ADMIN_PANEL)):
            boxes = self.scroll_boxes(page)
            self.assertGreaterEqual(len(boxes), 1, name)
            for selector, rule in boxes:
                seen += 1
                self.assertIn("position:relative", rule, f"{name}: {selector}")
        self.assertGreaterEqual(seen, 4)

    def test_the_matrix_cards_own_style_does_the_same_wherever_it_is_defined(self):
        boxes = self.scroll_boxes(Path(matrix_pages.__file__).read_text(encoding="utf-8"))
        self.assertTrue(boxes)
        for selector, rule in boxes:
            self.assertIn("position:relative", rule, selector)

    def test_the_hidden_label_that_caused_it_is_still_hidden_so_nothing_else_changed(self):
        rules = dict(css_rules(PANEL))
        self.assertIn("position:absolute", rules[".sr"])
        self.assertIn("width:1px", rules[".sr"])


# ---- 2. Which nodes are up (2026-11-17 folded the two big cards into one line; 2026-11-23 the card was removed: it repeated the Controls and told him nothing) -------------------
class NodeStatusIsOneStripTests(unittest.TestCase):
    STATE = {"self": {"node": "CORE", "access": "on", "preferred": "CORE", "alerting_now": True, "studios": {}}, "peer": {"node": "VPS", "reachable": True, "access": "on", "preferred": "CORE", "alerting_now": False, "studios": {}}}

    def strip(self, state):
        return tsc.panel_eval(["render(" + json.dumps(state) + "), $('node-strip').children.map(function (c) { return [c.className, __text(c)]; })"])[0]

    def test_the_nodes_card_is_gone_and_a_strip_sits_in_the_controls_card(self):
        for needle in ('id="nodes-card"', 'id="nodes"', "nodes-sub", "nodeSummary", "Sees the other node"):
            self.assertNotIn(needle, PANEL, needle)
        controls = PANEL[PANEL.index('id="controls"'):]
        controls = controls[:controls.index("</section>")]
        self.assertIn('id="node-strip" role="status" aria-live="polite"', controls)                      # said to a screen reader when a node drops out

    def test_an_admin_never_gets_the_strip(self):
        bare = re.sub(r"<style>.*?</style>", "", ADMIN_PANEL, flags=re.S)
        for needle in ('id="node-strip"', "renderNodeStrip", "nodePillText"):
            self.assertNotIn(needle, bare, needle)

    def test_both_nodes_up_says_who_is_sending_alerts_and_nothing_else(self):
        out = self.strip(self.STATE)
        self.assertEqual(out, [["node-pill up", "CORE online, sending alerts"], ["node-pill up", "VPS online"]])

    def test_the_node_that_is_not_alerting_is_not_called_alerting_and_the_other_can_be_the_one_sending(self):
        swapped = {"self": {**self.STATE["self"], "alerting_now": False}, "peer": {**self.STATE["peer"], "alerting_now": True}}
        self.assertEqual(self.strip(swapped), [["node-pill up", "CORE online"], ["node-pill up", "VPS online, sending alerts"]])

    def test_a_node_that_did_not_answer_is_said_in_words_with_its_reason_and_looks_down(self):
        down = {**self.STATE, "peer": {"node": "VPS", "reachable": False, "reason": "no answer"}}
        self.assertEqual(self.strip(down), [["node-pill up", "CORE online, sending alerts"], ["node-pill down", "VPS not reached: no answer"]])

    def test_a_node_with_no_name_and_no_reason_still_reads_properly(self):
        down = {**self.STATE, "peer": {"reachable": False}}
        self.assertEqual(self.strip(down)[1], ["node-pill down", "the other node not reached"])

    def test_the_old_facts_are_not_repeated_here_because_the_controls_card_already_shows_them(self):
        text = " ".join(pill[1] for pill in self.strip(self.STATE))
        for word in ("Access", "Preferred", "Alerting now", "preferred", "says"):
            self.assertNotIn(word, text)

    def test_a_name_that_looks_like_markup_is_plain_text(self):
        evil = {**self.STATE, "peer": {"node": "<b>VPS</b>", "reachable": True, "alerting_now": False, "studios": {}}}
        self.assertEqual(self.strip(evil)[1][1], "<b>VPS</b> online")
        for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, tsp.function_body(PANEL, "renderNodeStrip") + tsp.function_body(PANEL, "nodePillText"))

    def test_the_words_carry_the_meaning_and_the_dot_is_hidden_from_screen_readers(self):
        self.assertIn('dot.setAttribute("aria-hidden", "true")', tsp.function_body(PANEL, "renderNodeStrip"))
        rule = re.search(r"\.node-pill\.down \{[^}]*\}", PANEL).group(0)
        self.assertIn("color:var(--bad)", rule)


# ---- 3. Typed twice -------------------------------------------------------------------------------------------------------------------------------
POSTS = "__pending.filter(function (p) { return p.options && p.options.method === 'POST' && p.path === '%s'; })"


class PasswordTypedTwiceTests(unittest.TestCase):
    def test_every_password_form_has_a_second_box(self):
        for page, ids in ((PANEL, ("add-pass2", "reset-pass2")), (STAFF_PAGE, ("pw-new2",))):
            for box in ids:
                self.assertRegex(page, rf'<input id="{box}" type="password" autocomplete="new-password"', box)
        for text in ("Type it again", "Type the new password again"):
            self.assertTrue(text in PANEL or text in STAFF_PAGE, text)

    def problem(self, page, first, again):
        return tsc.node_eval(tsp.function_body(page, "passwordAgainProblem"), [f"passwordAgainProblem({json.dumps(first)}, {json.dumps(again)})"])[0]

    def test_the_rule_asks_for_the_second_box_and_refuses_a_pair_that_differs(self):
        for page in (PANEL, STAFF_PAGE):
            self.assertEqual(self.problem(page, "secret-one", "secret-one"), "")
            self.assertEqual(self.problem(page, "", ""), "")                                                      # the server's own rule explains an empty one
            self.assertEqual(self.problem(page, "secret-one", ""), "Type the password again in the second box.")
            self.assertEqual(self.problem(page, "secret-one", "secret-two"), "The two passwords are not the same. Nothing was saved.")
            self.assertEqual(self.problem(page, "secret-one", "Secret-one"), "The two passwords are not the same. Nothing was saved.")     # case counts

    def click(self, setup, button):
        return "(function () { __pending.length = 0; " + setup + " $('" + button + "').listeners.click({}); return " + (POSTS % "/control/panel/staff") + ".map(function (p) { return JSON.parse(p.options.body); }); })()"

    def test_adding_a_person_with_two_different_passwords_sends_nothing_and_says_why(self):
        out = tsc.panel_eval([self.click("$('add-user').value='newbie'; $('add-display').value='New'; $('add-pass').value='secret-one'; $('add-pass2').value='secret-two';", "add-go"),
                              "[$('staffmsg').textContent, $('staffmsg').style.color]"])
        self.assertEqual(out[0], [])
        self.assertEqual(out[1], ["The two passwords are not the same. Nothing was saved.", "var(--bad)"])

    def test_adding_a_person_with_the_same_password_twice_sends_it_once_and_never_sends_the_second_box(self):
        out = tsc.panel_eval([self.click("$('add-user').value='newbie'; $('add-display').value='New'; $('add-pass').value='secret-one'; $('add-pass2').value='secret-one';", "add-go")])
        self.assertEqual(len(out[0]), 1)
        self.assertEqual(out[0][0], {"action": "add_person", "username": "newbie", "display": "New", "password": "secret-one"})

    def test_a_reset_is_checked_the_same_way(self):
        out = tsc.panel_eval([self.click("$('reset-user').value='ada'; $('reset-pass').value='secret-one'; $('reset-pass2').value='secret-two';", "reset-go"),
                              self.click("$('reset-user').value='ada'; $('reset-pass').value='secret-one'; $('reset-pass2').value='secret-one';", "reset-go")])
        self.assertEqual(out[0], [])
        self.assertEqual(out[1], [{"action": "reset_password", "username": "ada", "password": "secret-one"}])

    def test_both_boxes_are_emptied_after_a_save_and_kept_after_a_refusal(self):
        view = json.dumps(tsc.panel_view())
        out = tsc.panel_eval([self.click("$('reset-user').value='ada'; $('reset-pass').value='secret-one'; $('reset-pass2').value='secret-one';", "reset-go"), f"__answer({view})",
                              "[$('reset-pass').value, $('reset-pass2').value]",
                              self.click("$('reset-user').value='ada'; $('reset-pass').value='secret-one'; $('reset-pass2').value='oops';", "reset-go"), "[$('reset-pass').value, $('reset-pass2').value]"])
        self.assertEqual(out[2], ["", ""])
        self.assertEqual(out[4], ["secret-one", "oops"])                                                         # a typo is fixed by retyping one box, not both

    def test_the_staff_page_checks_my_own_new_password_twice_too(self):
        def attempt(second):
            setup = "$('pw-current').value='old-one'; $('pw-new').value='new-secret'; $('pw-new2').value=" + json.dumps(second) + ";"
            return tsc.page_eval(["(function () { __pending.length = 0; " + setup + " $('pw-go').listeners.click({}); return " + (POSTS % "/staff/act")
                                  + ".map(function (p) { return JSON.parse(p.options.body); }); })()", "$('message').textContent"])
        different, same = attempt("new-secrex"), attempt("new-secret")
        self.assertEqual(different[0], [])
        self.assertEqual(different[1], "The two passwords are not the same. Nothing was saved.")
        self.assertEqual(same[0], [{"action": "change_password", "current": "old-one", "new": "new-secret"}])


# ---- 4. A password for anyone, from the people table ---------------------------------------------------------------------------------------------
class SetAPasswordForAnyoneTests(unittest.TestCase):
    PEOPLE = [{"username": "ada", "display": "Ada Obi", "active": True, "role": "admin", "on_shift": False, "since": None, "long": False},
              {"username": "kemi", "display": "Kemi", "active": True, "role": "staff", "on_shift": False, "since": None, "long": False},
              {"username": "old", "display": "Old", "active": False, "role": "staff", "on_shift": False, "since": None, "long": False}]

    def test_every_active_person_including_an_admin_has_a_set_password_button_and_a_disabled_one_does_not(self):
        out = tsc.panel_eval(["renderStaff(" + json.dumps(tsc.panel_view(people=self.PEOPLE)) + ", true), 0",
                              "$('people').children.map(function (row) { return [row.children[1].children[0].children[1]._text, __buttons(row)]; })"])[1]     # a card (2026-11-23): avatar, then the main part (name and username), then the actions
        by_name = {name: buttons for name, buttons in out}
        self.assertIn("Set password", by_name["ada"])
        self.assertIn("Set password", by_name["kemi"])
        self.assertNotIn("Set password", by_name["old"])

    def test_pressing_it_picks_that_person_opens_the_reset_section_and_puts_the_cursor_in_the_password_box(self):
        out = tsc.panel_eval(["renderStaff(" + json.dumps(tsc.panel_view(people=self.PEOPLE)) + ", true), 0",
                              "(function () { var row = $('people').children[0]; __find(row, function (n) { return n.tag === 'button' && n._text === 'Set password'; }).listeners.click({});"
                              " return [$('reset-user').value, $('sec-reset').open, __focused === $('reset-pass')]; })()"])[1]
        self.assertEqual(out, ["ada", True, True])

    def test_the_reset_list_says_who_is_an_admin_and_hints_at_the_long_rule(self):
        out = tsc.panel_eval(["renderStaff(" + json.dumps(tsc.panel_view(people=self.PEOPLE)) + ", true), 0", "$('reset-user').children.map(function (o) { return o._text; })"])[1]
        self.assertEqual(out, ["Ada Obi (ada) - admin", "Kemi (kemi)"])
        self.assertIn("12 characters", PANEL.split('id="sec-reset"')[1].split("</details>")[0])
        self.assertIn("12 characters", PANEL.split('id="sec-add"')[1].split("</details>")[0])


class AdminPasswordRuleOnResetTests(taw.AdminBase):
    def test_a_short_password_for_an_admin_is_refused_with_a_sentence_and_changes_nothing(self):
        self.make_admin("ada")
        before = self.rows()
        reply = self.panel({"action": "reset_password", "username": "ada", "password": taw.FOUR_DIGITS})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("12 characters", reply.content["error"])
        self.assertNotIn(taw.FOUR_DIGITS, json.dumps(reply.content))
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.sign_in("ada", taw.LONG_PASSWORD, door=taw.MAIN_DOOR).status_code, 200)            # the old one still works

    def test_a_long_password_for_an_admin_works_from_outside_the_office_and_the_old_one_stops(self):
        self.make_admin("ada")
        self.assertEqual(self.panel({"action": "reset_password", "username": "ada", "password": "a brand new long pass"}).status_code, 200)
        self.assertEqual(self.sign_in("ada", "a brand new long pass", door=taw.MAIN_DOOR).status_code, 200)
        self.assertEqual(self.sign_in("ada", taw.LONG_PASSWORD, door=taw.MAIN_DOOR).status_code, 401)

    def test_a_staff_person_keeps_the_simple_rule_and_an_admin_who_is_taken_back_to_staff_gets_it_back(self):
        self.add("kemi")
        self.assertEqual(self.panel({"action": "reset_password", "username": "kemi", "password": taw.FOUR_DIGITS}).status_code, 200)
        self.make_admin("ada")
        self.assertEqual(self.panel({"action": "make_staff", "username": "ada"}).status_code, 200)
        self.assertEqual(self.panel({"action": "reset_password", "username": "ada", "password": taw.FOUR_DIGITS}).status_code, 200)

    def test_the_refusal_is_the_same_whichever_way_the_password_is_too_short_for_staff(self):
        self.make_admin("ada")
        reply = self.panel({"action": "reset_password", "username": "ada", "password": "abc"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("at least 4 characters", reply.content["error"])                                          # the staff rule is checked first, in its own words


# ---- 5. The Support link -------------------------------------------------------------------------------------------------------------------------
# The behaviour tests of the link itself live with the old ones they replace (ops/test_control_wiring.py DashboardLinkTests, ops/test_staff_wiring.py AppSignInLinkTests). Here: how the
# foot link looks, which is what "quiet" means in numbers.
class SupportFooterLookTests(taw.tcw.Wiring):
    TOOLBAR_PAGE = "<html><body><div class='toolbar'><button>a</button><!--staff-link--></div><p>live status</p></body></html>"

    def test_the_link_is_quiet_but_readable_and_big_enough_to_press(self):
        page = listener._with_super_link(self.TOOLBAR_PAGE, taw.tcw.FakeRequest({}))
        rule = dict(css_rules(page))["a.wd-support"]
        self.assertIn("min-height:44px", rule)                                                                # a 44 px touch target
        self.assertRegex(rule, r"color:#(8e9db3|aab7cc|c3cedd)")                                              # muted, still well above 4.5:1 on the dark page
        self.assertRegex(page, r"a\.wd-support\{[^}]*font:500 12px")                                          # small, as quiet as a footnote
        self.assertIn("a.wd-support:focus-visible", page)                                                     # and a keyboard user can see where they are

    def test_it_is_in_the_flow_of_the_page_at_the_very_foot_not_floating(self):
        page = listener._with_super_link(self.TOOLBAR_PAGE, taw.tcw.FakeRequest({}))
        self.assertNotIn("position:fixed", page)
        self.assertEqual(page.count('class="wd-support"'), 1)
        self.assertGreater(page.index('class="wd-support"'), page.index("live status"))
        self.assertTrue(page.rstrip().endswith("</body></html>"))


# ---- 6. A way back to the dashboard from the sign-in page ---------------------------------------------------------------------------------------------
class SignInBackToDashboardTests(taw.tsw.StaffWiring):
    """His words (2026-11-17): after a log out the sign-in page offered only the staff address; it must offer the dashboard too. On this node's own addresses the link is "/" (the dashboard
    that is served here: Core's on Core, the standby's on the standby). On the staff address there is no dashboard, so it is the public dashboard's own address, the one the Staff page
    already uses (DASHBOARD_URL), and only when that is a plain https address."""
    LINK = re.compile(r'<a href="([^"]*)">Back to the dashboard</a>')

    def sign_in_page(self, door):
        content = taw.run(listener.control_login_page(taw.greq(door=door))).content
        return content.decode("utf-8") if isinstance(content, bytes) else content

    def test_the_name_and_password_page_has_exactly_one_way_back_under_the_card_and_it_is_the_local_dashboard(self):
        page = access.login_page_password()
        found = self.LINK.findall(page)
        self.assertEqual(found, ["/"])
        self.assertGreater(page.index("Back to the dashboard"), page.index('id="message"'))
        self.assertLess(page.index("Back to the dashboard"), page.index("<script>"))
        self.assertNotIn("https://", page)                                                   # the template itself still names no address

    def test_the_old_key_page_has_it_too(self):
        self.assertEqual(self.LINK.findall(access.login_page()), ["/"])

    def test_the_link_is_a_big_visible_target_a_keyboard_user_can_see(self):
        for page in (access.login_page_password(), access.login_page()):
            self.assertIn("min-height:48px", page.replace(" ", ""))
            self.assertIn(".back a:focus-visible", page)

    def test_a_dashboard_address_is_used_only_when_it_is_a_plain_https_address(self):
        good = "https://watchdog.corp.example/"
        self.assertEqual(self.LINK.findall(access.login_page_password(dashboard_url=good)), [good])
        for bad in ("javascript:alert(1)", "http://watchdog.example.org/", "https://a b/", 'https://x"onmouseover="y', "https://x/<script>", "//evil.example.org", "", None, 5, "https://" + "a" * 300):
            with self.subTest(bad):
                self.assertEqual(self.LINK.findall(access.login_page_password(dashboard_url=bad)), ["/"])

    def test_on_the_staff_address_it_is_the_public_dashboard_and_everywhere_else_it_is_the_local_one(self):
        self.assertEqual(self.LINK.findall(listener._login_page_html()), ["/"])
        self.assertEqual(self.LINK.findall(listener._login_page_html(on_door=True)), [listener.DASHBOARD_URL])

    def test_the_sign_in_route_gives_the_staff_address_the_public_link_and_every_other_address_the_local_one(self):
        page = self.sign_in_page(taw.MAIN_DOOR)
        self.assertEqual(self.LINK.findall(page), ["/"])
        page = self.sign_in_page(taw.DOOR)
        self.assertEqual(self.LINK.findall(page), [listener.DASHBOARD_URL])

    def test_the_staff_hint_is_still_there_beside_it(self):
        page = access.login_page_password(staff_url="https://staff.example.org/staff")
        self.assertIn("the staff address", page)
        self.assertEqual(len(self.LINK.findall(page)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
