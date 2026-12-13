# File:         test_control_access.py
# Purpose:      Tests of core-listener/app/control_access.py: the control key, the short-lived browser session, which requests the OFF gate lets through, and the page users see.
# Inputs:       None (made-up keys, tokens and a fixed clock).
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/control_access.py (pure logic: no network, no clock of its own).
"""Run: python ops/test_control_access.py

What is proven here, in plain words: the control key is checked safely and an unset key opens nothing; a browser session is signed, expires, dies when the key is
rotated and can be neither forged nor extended; while access is OFF a user gets the branded page or a 503 for everything except what the system itself needs
(ingest, health, the control door, harmless icons), and an unknown path is closed, not open; the page is one self-contained file with no outside resources.
"""
import importlib
import json
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

LISTENER_DIR = Path(__file__).resolve().parent.parent / "core-listener"
sys.path.insert(0, str(LISTENER_DIR))
access = importlib.import_module("app.control_access")

T0 = datetime(2026, 10, 25, 14, 30, 0, tzinfo=timezone.utc)
KEY = "k" * 40
OTHER = "o" * 40


class KeyTests(unittest.TestCase):
    def test_the_right_key_matches(self):
        self.assertTrue(access.key_matches(KEY, KEY))

    def test_a_wrong_key_does_not(self):
        for offered in (OTHER, KEY + "x", KEY[:-1], KEY.upper(), " " + KEY, ""):
            self.assertFalse(access.key_matches(KEY, offered), offered)

    def test_nothing_offered_never_matches(self):
        for offered in (None, 5, b"x", ["k"]):
            self.assertFalse(access.key_matches(KEY, offered))

    def test_an_unset_key_opens_nothing_not_even_an_empty_offer(self):
        for configured in ("", None, "   "):
            for offered in ("", None, "anything", "   "):
                self.assertFalse(access.key_matches(configured, offered))

    def test_a_non_ascii_offer_is_a_miss_not_a_crash(self):
        self.assertFalse(access.key_matches(KEY, "ké" * 20))


class SessionGenerationTests(unittest.TestCase):
    """A session is signed under a generation the server can change: that is how a log out or a new password ends every open session at once."""
    G1, G2 = "a" * 32, "b" * 32

    def test_a_session_verifies_only_under_the_generation_it_was_signed_with(self):
        token = access.issue_session(KEY, T0, 3600, self.G1)
        self.assertTrue(access.verify_session(KEY, token, T0, self.G1))
        self.assertFalse(access.verify_session(KEY, token, T0, self.G2))
        self.assertFalse(access.verify_session(KEY, token, T0))                       # the default generation is a different one

    def test_the_default_generation_still_works_as_before(self):
        token = access.issue_session(KEY, T0, 3600)
        self.assertTrue(access.verify_session(KEY, token, T0))
        self.assertFalse(access.verify_session(KEY, token, T0, self.G1))

    def test_the_generation_is_not_a_part_of_the_token_so_it_cannot_be_read_or_forged_from_it(self):
        self.assertNotIn(self.G1, access.issue_session(KEY, T0, 3600, self.G1))

    def test_a_generation_that_is_not_lowercase_hex_is_refused_and_never_raises_when_verifying(self):
        for bad in ("not hex!", "A" * 8, "a" * 65, None, 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                access.issue_session(KEY, T0, 3600, bad)
            self.assertFalse(access.verify_session(KEY, access.issue_session(KEY, T0, 3600), T0, bad))


class KeyStrengthTests(unittest.TestCase):
    def test_unset_is_fine_the_feature_is_simply_off(self):
        self.assertIsNone(access.control_key_problem("", ()))

    def test_a_short_key_is_a_problem(self):
        self.assertIn("at least", access.control_key_problem("short", ()))

    def test_a_key_that_equals_another_secret_is_a_problem(self):
        self.assertIn("different", access.control_key_problem(KEY, (OTHER, KEY)))

    def test_a_good_distinct_key_is_fine(self):
        self.assertIsNone(access.control_key_problem(KEY, (OTHER, "", None)))

    def test_the_problem_text_never_contains_the_key(self):
        for key, others in (("short", ()), (KEY, (KEY,))):
            self.assertNotIn(key, access.control_key_problem(key, others))


class SessionTests(unittest.TestCase):
    def test_a_fresh_session_verifies(self):
        token = access.issue_session(KEY, T0, 3600)
        self.assertTrue(access.verify_session(KEY, token, T0))
        self.assertTrue(access.verify_session(KEY, token, T0 + timedelta(seconds=3599)))

    def test_it_expires_exactly_at_the_end(self):
        token = access.issue_session(KEY, T0, 3600)
        self.assertFalse(access.verify_session(KEY, token, T0 + timedelta(seconds=3600)))
        self.assertFalse(access.verify_session(KEY, token, T0 + timedelta(days=2)))

    def test_rotating_the_key_kills_every_session(self):
        token = access.issue_session(KEY, T0, 3600)
        self.assertFalse(access.verify_session(OTHER, token, T0))

    def test_a_changed_expiry_is_refused(self):
        version, expiry, mac = access.issue_session(KEY, T0, 3600).split(".")
        later = str(int(expiry) + 86400)
        self.assertFalse(access.verify_session(KEY, ".".join((version, later, mac)), T0))

    def test_a_changed_signature_is_refused(self):
        version, expiry, mac = access.issue_session(KEY, T0, 3600).split(".")
        flipped = ("0" if mac[0] != "0" else "1") + mac[1:]
        self.assertFalse(access.verify_session(KEY, ".".join((version, expiry, flipped)), T0))

    def test_garbage_is_false_and_never_raises(self):
        for token in ("", "x", "v1..", "v1.abc.def", "v1.99999999999.zz", "v2.1.2", "a.b.c.d", None, 5, b"v1.1.2", "v1.-5.00"):
            self.assertFalse(access.verify_session(KEY, token, T0), repr(token))

    def test_an_unset_key_verifies_nothing(self):
        token = access.issue_session(KEY, T0, 3600)
        for empty in ("", None):
            self.assertFalse(access.verify_session(empty, token, T0))

    def test_an_unset_key_cannot_issue(self):
        with self.assertRaises(ValueError):
            access.issue_session("", T0, 3600)

    def test_the_lifetime_has_bounds(self):
        for ttl in (0, 59, 86401, -1):
            with self.assertRaises(ValueError):
                access.issue_session(KEY, T0, ttl)

    def test_the_token_is_cookie_safe_and_does_not_contain_the_key(self):
        token = access.issue_session(KEY, T0, 3600)
        self.assertRegex(token, r"^[A-Za-z0-9._-]+$")
        self.assertNotIn(KEY, token)

    def test_two_sessions_issued_at_different_times_differ(self):
        self.assertNotEqual(access.issue_session(KEY, T0, 3600), access.issue_session(KEY, T0 + timedelta(seconds=1), 3600))

    def test_a_naive_time_is_refused(self):
        with self.assertRaises(ValueError):
            access.issue_session(KEY, datetime(2026, 10, 25), 3600)
        self.assertFalse(access.verify_session(KEY, access.issue_session(KEY, T0, 3600), datetime(2026, 10, 25)))


class OfficePassTests(unittest.TestCase):
    """The office PC's door pass (his choice, 2026-11-10): a signed, short-lived token the standby hands to a browser that showed a listed certificate at the staff door, so the same PC
    is recognised on the watchdog address. It proves that and nothing else, and it can never be taken for a login session."""

    def test_a_fresh_pass_verifies_until_the_moment_it_ends(self):
        token = access.issue_pass(KEY, T0, 3600)
        self.assertTrue(access.verify_pass(KEY, token, T0))
        self.assertTrue(access.verify_pass(KEY, token, T0 + timedelta(seconds=3599)))
        self.assertFalse(access.verify_pass(KEY, token, T0 + timedelta(seconds=3600)))

    def test_a_pass_lasts_between_a_minute_and_a_week(self):
        for seconds in (59, 604801, 0, -5):
            with self.assertRaises(ValueError):
                access.issue_pass(KEY, T0, seconds)
        for seconds in (60, 604800, 259200):
            self.assertTrue(access.verify_pass(KEY, access.issue_pass(KEY, T0, seconds), T0))

    def test_another_key_cannot_verify_it_and_it_cannot_be_forged_or_extended(self):
        token = access.issue_pass(KEY, T0, 3600)
        self.assertFalse(access.verify_pass(OTHER, token, T0))
        version, expiry, mac = token.split(".")
        self.assertFalse(access.verify_pass(KEY, f"{version}.{int(expiry) + 86400}.{mac}", T0))          # a later expiry with the old signature
        self.assertFalse(access.verify_pass(KEY, f"{version}.{expiry}.{'0' * 64}", T0))
        self.assertFalse(access.verify_pass(KEY, f"{version}.{expiry}.{mac.upper()}", T0))

    def test_a_login_session_is_not_a_pass_and_a_pass_is_not_a_login_session(self):
        session = access.issue_session(KEY, T0, 3600, "")
        self.assertFalse(access.verify_pass(KEY, session, T0))
        self.assertFalse(access.verify_session(KEY, access.issue_pass(KEY, T0, 3600), T0))
        self.assertFalse(access.verify_session(KEY, access.issue_pass(KEY, T0, 3600), T0, "ab"))

    def test_the_pass_carries_no_name_and_no_secret(self):
        token = access.issue_pass(KEY, T0, 3600)
        self.assertNotIn(KEY, token)
        self.assertRegex(token, r"^p1\.[0-9]{10}\.[0-9a-f]{64}$")

    def test_rubbish_never_raises_and_never_verifies(self):
        for junk in (None, 5, b"x", ["p1"], "", "p1", "p1.1.2", "p1..", "x" * 500, "v1." + "9" * 12 + "." + "a" * 64, "p1." + "9" * 13 + "." + "a" * 64):
            with self.subTest(junk=junk):
                self.assertFalse(access.verify_pass(KEY, junk, T0))
        token = access.issue_pass(KEY, T0, 3600)
        self.assertFalse(access.verify_pass("", token, T0))
        self.assertFalse(access.verify_pass(None, token, T0))
        self.assertFalse(access.verify_pass(KEY, token, datetime(2026, 10, 25)))                  # a clock without a time zone is refused, not guessed
        with self.assertRaises(ValueError):
            access.issue_pass("", T0, 3600)
        with self.assertRaises(ValueError):
            access.issue_pass(KEY, datetime(2026, 10, 25), 3600)


class GateTests(unittest.TestCase):
    ALWAYS_OPEN =[("POST", "/heartbeat"), ("POST", "/event"), ("GET", "/health"), ("POST", "/alerts/reset"), ("GET", "/control"), ("POST", "/control"),
                   ("POST", "/control/session"), ("GET", "/control/login"), ("GET", "/robots.txt"), ("GET", "/manifest.json"), ("GET", "/sw.js"),
                   ("GET", "/offline.html"), ("GET", "/favicon.ico"), ("GET", "/icon-192.png"), ("GET", "/icon-512.png"), ("GET", "/icon-512-maskable.png"),
                   ("GET", "/apple-touch-icon.png")]

    def test_while_access_is_on_everything_is_allowed(self):
        for method, path in self.ALWAYS_OPEN + [("GET", "/"), ("GET", "/status"), ("GET", "/stream"), ("GET", "/topology"), ("GET", "/whatever")]:
            self.assertEqual(access.gate_request(method, path, access_on=True, is_super=False), access.ALLOW)

    def test_the_super_user_is_allowed_everything_while_off(self):
        for method, path in [("GET", "/"), ("GET", "/status"), ("GET", "/stream"), ("GET", "/topology"), ("GET", "/anything")]:
            self.assertEqual(access.gate_request(method, path, access_on=False, is_super=True), access.ALLOW)

    def test_while_off_the_system_doors_stay_open(self):
        for method, path in self.ALWAYS_OPEN:
            self.assertEqual(access.gate_request(method, path, access_on=False, is_super=False), access.ALLOW, path)

    def test_while_off_the_two_pages_show_the_branded_page(self):
        for path in ("/", "/topology"):
            self.assertEqual(access.gate_request("GET", path, access_on=False, is_super=False), access.PAGE)

    def test_while_off_data_is_closed(self):
        for path in ("/status", "/stream"):
            self.assertEqual(access.gate_request("GET", path, access_on=False, is_super=False), access.DATA)

    def test_while_off_an_unknown_or_look_alike_path_is_closed_not_open(self):
        for path in ("/whatever", "/status/", "/STATUS", "/health/x", "/healthz", "//status", "/controls", "/control2", "/heartbeat/x", "/icon-192.png.js", ""):
            self.assertEqual(access.gate_request("GET", path, access_on=False, is_super=False), access.DATA, path)

    def test_the_page_decision_applies_only_to_a_page_get(self):
        self.assertEqual(access.gate_request("POST", "/", access_on=False, is_super=False), access.DATA)

    def test_a_query_string_cannot_change_the_decision(self):
        self.assertEqual(access.gate_request("GET", "/status?x=/health", access_on=False, is_super=False), access.DATA)


class PageTests(unittest.TestCase):
    PAGE = access.unavailable_page()

    def test_it_says_what_was_agreed(self):
        for text in ("Service temporarily unavailable", "This monitoring service is temporarily unavailable.",
                     "To find out more, or to have access restored, please contact ClarixTech.", "Contact ClarixTech", "support@corp.example"):
            self.assertIn(text, self.PAGE)

    def test_no_visitor_is_ever_told_the_service_is_switched_off(self):
        # His words (2026-11-16): "do not say it is switched off". The three things a visitor can be shown, and the two refusals a staff person can meet.
        staff_pages = importlib.import_module("app.staff_pages")
        shown = [self.PAGE, access.off_overlay_html(), access.OFF_TEXT, json.dumps(access.unavailable_data()), staff_pages.staff_page("https://watchdog.example/")]
        for text in shown:
            self.assertNotIn("switched off", text.lower())
            self.assertNotIn("switched on", text.lower())
        self.assertIn("temporarily unavailable", access.OFF_TEXT)
        main_source = (Path(__file__).resolve().parent.parent / "core-listener" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("Access is switched off", main_source)                      # the staff sign-in refusal

    def test_the_contact_address_is_clarixtechs_and_never_the_old_one(self):
        self.assertEqual(access.SUPPORT_EMAIL, "support@corp.example")
        self.assertIn('href="mailto:support@corp.example"', self.PAGE)
        self.assertNotIn("clientmedia", self.PAGE)

    def test_the_button_goes_to_clarixtech_and_nowhere_else_leaves_the_page(self):
        self.assertIn('href="https://corp.example"', self.PAGE)
        urls = set(re.findall(r"https?://[^\s\"'<>)]+", self.PAGE))
        self.assertEqual(urls, {"https://corp.example"})

    def test_it_offers_staff_a_way_in(self):
        self.assertIn('<a class="staff" href="/control/login">Staff sign in</a>', self.PAGE)

    def test_it_is_one_self_contained_file_with_one_small_script_that_asks_only_this_site(self):
        self.assertEqual(self.PAGE.lower().count("<script"), 1)
        script = self.PAGE.split("<script>")[1].split("</script>")[0]
        self.assertNotIn("http", script)
        self.assertIn('fetch("/health"', script)
        self.assertNotIn("@import", self.PAGE)
        self.assertNotIn("<link", self.PAGE.lower())
        self.assertNotIn("<img", self.PAGE.lower())

    def test_it_comes_back_to_the_dashboard_by_itself_when_access_is_on_again(self):
        script = self.PAGE.split("<script>")[1].split("</script>")[0]
        self.assertIn("setInterval", script)
        self.assertIn('access === "on"', script)
        self.assertEqual(script.count("location.reload()"), 1)
        self.assertIn('sessionStorage.getItem("wd-resume")', script)        # it never reloads more than once in 20 s, so an odd answer cannot make it loop
        self.assertIn("Date.now() - last < 20000", script)
        self.assertIn('cache: "no-store"', script)
        self.assertIn(".catch(function () {})", script)                 # a failed check never reloads and never shows an error

    def test_it_is_a_proper_accessible_page(self):
        for text in ("<!doctype html>", '<html lang="en">', 'name="viewport"', "<title>", "<main", "<h1", ":focus-visible", "prefers-reduced-motion"):
            self.assertIn(text, self.PAGE)

    def test_it_asks_not_to_be_indexed(self):
        self.assertIn("noindex", self.PAGE)

    def test_it_holds_no_dash_no_section_sign_no_secret(self):
        self.assertNotIn(chr(0x2014), self.PAGE)
        self.assertNotIn(chr(0xA7), self.PAGE)
        self.assertTrue(self.PAGE.isascii())

    def test_it_is_small(self):
        self.assertLess(len(self.PAGE.encode("utf-8")), 12000)

    def test_the_data_answer_is_a_short_plain_message(self):
        self.assertEqual(access.unavailable_data(), {"error": "service temporarily unavailable", "detail": "This service is temporarily unavailable. Contact ClarixTech."})


class OffScreenTests(unittest.TestCase):
    """The same message as a layer that a dashboard which is already open puts over itself the moment access is switched OFF: no refresh, and the page (with the
    browser's permission to play the siren) stays alive underneath."""
    HTML = access.off_overlay_html()

    def test_it_starts_hidden_and_keeps_hidden_hidden(self):
        self.assertIn('id="off-screen"', self.HTML)
        self.assertRegex(self.HTML, r'<div id="off-screen"[^>]* hidden')
        self.assertIn("#off-screen[hidden]", self.HTML)                    # a display rule must never override the hidden attribute

    def test_it_says_the_same_things_as_the_page(self):
        for text in ("Service temporarily unavailable", "This monitoring service is temporarily unavailable.",
                     "To find out more, or to have access restored, please contact ClarixTech.", "Contact ClarixTech", "support@corp.example", "Staff sign in"):
            self.assertIn(text, self.HTML)

    def test_it_covers_the_page_and_sits_above_the_banner(self):
        self.assertIn("position:fixed", self.HTML)
        self.assertIn("inset:0", self.HTML)
        self.assertIn("z-index:100000", self.HTML)                          # the OFF banner is 99999

    def test_it_has_no_script_and_nothing_outside(self):
        self.assertNotIn("<script", self.HTML.lower())
        self.assertEqual(set(re.findall(r"https?://[^\s\"'<>)]+", self.HTML)), {"https://corp.example"})
        self.assertNotIn("clientmedia", self.HTML)

    def test_it_is_announced_politely_and_plain_ascii_without_dashes(self):
        self.assertIn('role="status"', self.HTML)
        self.assertTrue(self.HTML.isascii())
        self.assertNotIn(chr(0x2014), self.HTML)
        self.assertNotIn(chr(0xA7), self.HTML)


class PanelLivePollTests(unittest.TestCase):
    def test_the_panel_asks_for_both_nodes_every_four_seconds_so_a_change_from_anywhere_shows_without_a_refresh(self):
        page = access.panel_page()
        self.assertIn("setInterval(load, 4000);", page)
        self.assertNotIn("setInterval(load, 10000);", page)


class LoginPageTests(unittest.TestCase):
    PAGE = access.login_page()

    def test_it_trades_the_key_for_a_session_and_nothing_else(self):
        self.assertIn('"/control/session"', self.PAGE)
        self.assertIn('type="password"', self.PAGE)
        self.assertIn('<label for="key">', self.PAGE)
        self.assertIn('aria-live="polite"', self.PAGE)

    def test_it_has_no_form_and_no_outside_resource(self):
        self.assertNotIn("<form", self.PAGE.lower())           # the security policy forbids form posts
        self.assertNotIn("http://", self.PAGE)
        self.assertNotIn("https://", self.PAGE)
        self.assertNotIn("<link", self.PAGE.lower())

    def test_the_key_never_goes_into_the_address(self):
        self.assertNotIn("location.search", self.PAGE)
        self.assertNotIn("?key=", self.PAGE)

    def test_it_is_small_plain_ascii_without_dashes(self):
        self.assertTrue(self.PAGE.isascii())
        self.assertNotIn(chr(0x2014), self.PAGE)
        self.assertLess(len(self.PAGE.encode("utf-8")), 6000)


class PasswordLoginPageTests(unittest.TestCase):
    PAGE = access.login_page_password()

    def test_it_asks_for_a_name_and_a_password_and_nothing_else(self):
        self.assertIn('autocomplete="username"', self.PAGE)
        self.assertIn('autocomplete="current-password"', self.PAGE)
        self.assertIn('type="password"', self.PAGE)
        self.assertEqual(self.PAGE.count("<input"), 2)
        self.assertNotIn("control key", self.PAGE.lower())

    def test_it_trades_them_for_a_session_and_opens_the_panel(self):
        self.assertIn('"/control/session"', self.PAGE)
        self.assertIn("user:", self.PAGE)
        self.assertIn("password:", self.PAGE)
        self.assertIn('"/control/panel"', self.PAGE)

    def test_it_says_so_plainly_when_the_try_was_refused_or_the_login_is_locked(self):
        self.assertIn("not accepted", self.PAGE)
        self.assertIn("429", self.PAGE)
        self.assertIn('aria-live="polite"', self.PAGE)

    def test_it_is_self_contained_small_ascii_and_accessible(self):
        self.assertNotIn("<form", self.PAGE.lower())
        self.assertNotIn("http://", self.PAGE)
        self.assertNotIn("https://", self.PAGE)
        self.assertTrue(self.PAGE.isascii())
        self.assertNotIn(chr(0x2014), self.PAGE)
        self.assertLess(len(self.PAGE.encode("utf-8")), 8000)
        for text in ("<!doctype html>", '<html lang="en">', 'name="viewport"', "<label", ":focus-visible", "noindex"):
            self.assertIn(text, self.PAGE)


class ControlButtonTests(unittest.TestCase):
    """The four control buttons (his request, 2026-11-16: follow the routing pattern, the value in force is the red one). The REAL functions of the panel script are run in Node."""
    PAGE = access.panel_page()
    SCRIPT = PAGE[PAGE.index("<script>") + len("<script>"):PAGE.index("</script>")]

    @classmethod
    def body(cls, name):
        start = cls.SCRIPT.index("function " + name + "(")
        depth, index = 0, cls.SCRIPT.index("{", start)
        while True:
            depth += 1 if cls.SCRIPT[index] == "{" else (-1 if cls.SCRIPT[index] == "}" else 0)
            if depth == 0:
                return cls.SCRIPT[start:index + 1]
            index += 1

    def run_js(self, expressions):
        import json
        import shutil
        import subprocess
        binary = shutil.which("node")
        self.assertTrue(binary, "Node is not installed")
        newline = chr(10)
        code = newline.join(self.body(name) for name in ("ctlButtonState", "ctlValue", "ctlNote")) + newline + newline.join(f"out.push(JSON.stringify({e}));" for e in expressions)
        program = "var out = [];" + newline + code + newline + "console.log(JSON.stringify(out));"
        done = subprocess.run([binary, "-e", program], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        return [json.loads(item) for item in json.loads(done.stdout)]

    def test_the_value_in_force_is_the_red_active_one_and_the_other_says_not_active(self):
        peer = '{reachable: true, value: "CORE"}'
        core, vps = self.run_js([f'ctlButtonState("CORE", "CORE", {peer}, {{working: false}})', f'ctlButtonState("VPS", "CORE", {peer}, {{working: false}})'])
        self.assertEqual((core["state"], core["word"]), ("active", "ACTIVE"))
        self.assertEqual((vps["state"], vps["word"], vps["disabled"]), ("inactive", "not active", False))

    def test_an_active_button_is_locked_only_while_both_nodes_agree(self):
        agree, silent = self.run_js(['ctlButtonState("ON", "ON", {reachable: true, value: "ON"}, {working: false})', 'ctlButtonState("ON", "ON", {reachable: false, value: ""}, {working: false})'])
        self.assertTrue(agree["disabled"])
        self.assertFalse(silent["disabled"])                  # the other node out of reach: pressing it is what repairs that node later

    def test_two_nodes_that_disagree_show_orange_on_both_buttons_and_neither_is_active(self):
        peer = '{reachable: true, value: "VPS"}'
        one, two = self.run_js([f'ctlButtonState("CORE", "CORE", {peer}, {{working: false}})', f'ctlButtonState("VPS", "CORE", {peer}, {{working: false}})'])
        for look in (one, two):
            self.assertEqual((look["state"], look["word"], look["disabled"]), ("error", "nodes disagree", False))

    def test_no_reading_yet_is_never_shown_as_active(self):
        look, note = self.run_js(['ctlButtonState("CORE", "", {reachable: true, value: "CORE"}, {working: false})', 'ctlNote("", {reachable: true, value: "CORE"}, "x")'])
        self.assertEqual((look["state"], look["word"], look["disabled"]), ("unavailable", "checking ...", True))
        self.assertEqual(note, "")

    def test_while_a_press_runs_everything_is_locked_and_the_pressed_one_says_switching(self):
        peer = '{reachable: true, value: "OFF"}'
        pressed, other, active = self.run_js([f'ctlButtonState("ON", "OFF", {peer}, {{working: true, pressed: "ON"}})', f'ctlButtonState("CORE", "CORE", {peer}, {{working: true, pressed: "ON"}})',
                                              f'ctlButtonState("OFF", "OFF", {peer}, {{working: true, pressed: "ON"}})'])
        self.assertEqual((pressed["state"], pressed["word"], pressed["disabled"]), ("switching", "SWITCHING ...", True))
        self.assertTrue(other["disabled"] and active["disabled"])
        self.assertEqual(active["state"], "active")           # the one in force stays red while another press runs

    def test_the_values_are_compared_in_capitals_whatever_the_server_sends(self):
        self.assertEqual(self.run_js(['ctlValue("on")', 'ctlValue("Core")', 'ctlValue(null)'])[0:3], ["ON", "CORE", ""])

    def test_the_note_names_a_disagreement_and_an_unreached_node(self):
        said, silent, fine = self.run_js(['ctlNote("CORE", {reachable: true, value: "VPS"}, "who sends the alerts")', 'ctlNote("ON", {reachable: false, value: ""}, "access")', 'ctlNote("ON", {reachable: true, value: "ON"}, "access")'])
        self.assertIn("this one says CORE, the other says VPS", said)
        self.assertIn("not reached", silent)
        self.assertEqual(fine, "")

    def test_the_panel_has_a_pair_of_buttons_for_each_choice_in_the_matrix_look(self):
        for needle in ('id="core"', 'id="vps"', 'id="on"', 'id="off"', "WHICH NODE SENDS THE ALERTS", "ACCESS FOR USERS", "mx-btn ctl-btn"):
            self.assertIn(needle, self.PAGE)
        self.assertNotIn("Use Core</button>", self.PAGE)      # the plain row of four buttons is gone: the words now live in the button's label and its printed state

    def test_a_press_remembers_which_button_so_the_pressed_one_can_say_switching(self):
        self.assertIn("pressedKey = action; busy(true);", self.body("press"))


class ReportsPanelTests(unittest.TestCase):
    """The Incident reports section of the panel (his request, 2026-11-16). The REAL display functions of the panel script are run in Node."""
    PAGE = ControlButtonTests.PAGE
    SCRIPT = ControlButtonTests.SCRIPT
    body = ControlButtonTests.__dict__["body"]                   # the same function-cutting helper, without re-running the button tests

    def run_reports_js(self, expressions):
        import json
        import shutil
        import subprocess
        binary = shutil.which("node")
        self.assertTrue(binary, "Node is not installed")
        newline = chr(10)
        code = newline.join(self.body(name) for name in ("staffSpan", "repClock", "repTimes", "repAfter", "repClipText", "repNoteText", "repFoundText", "repAnswerText", "repOnShiftText", "repLengthText", "repBarPct", "repPerDayText", "repFacts"))
        program = "var out = [];" + newline + code + newline + newline.join(f"out.push(JSON.stringify({e}));" for e in expressions) + newline + "console.log(JSON.stringify(out));"
        done = subprocess.run([binary, "-e", program], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        return [json.loads(item) for item in json.loads(done.stdout)]

    REPORT = ('{fid: "f1", playout: "MAIN - USA", cause: "Process Missing", latest_cause: "Off Air", alarms: 2, red_at: "2026-11-16T01:21:00+00:00", last_alarm_at: "2026-11-16T01:23:00+00:00", '
              'clips: ["Evening News.mp4"], assigned: ["Ada", "Kemi"], on_it: [{display: "Ada", at: "2026-11-16T01:22:30+00:00", after_s: 90}], status: "done", '
              'done: {by: "Ada", at: "2026-11-16T01:33:00+00:00", after_s: 720, note: "Restarted the player.", cause: "The player stopped or crashed", fix: "Restarted the player"}}')

    def test_the_table_cell_shows_the_cause_found_or_a_dash(self):
        out = self.run_reports_js(['repFoundText({done: null})', 'repFoundText({done: {cause: null}})', 'repFoundText({done: {}})', 'repFoundText({done: {cause: ""}})',
                                   'repFoundText({done: {cause: "Network or connection problem"}})'])
        self.assertEqual(out, ["-", "-", "-", "-", "Network or connection problem"])

    def test_the_resolve_answers_read_as_the_lists_words_not_finished_yet_or_not_stated(self):
        out = self.run_reports_js(['repAnswerText({done: null}, "cause")', 'repAnswerText({done: {cause: null, fix: null}}, "cause")', 'repAnswerText({done: {}}, "fix")',
                                   'repAnswerText({done: {cause: "Network or connection problem"}}, "cause")', 'repAnswerText({done: {cause: ""}}, "cause")'])
        self.assertEqual(out, ["Not finished yet.", "Not stated", "Not stated", "Network or connection problem", "Not stated"])         # never a blank, never "null"

    def test_a_clip_nobody_recorded_is_called_not_recorded_never_none(self):
        listed, unlisted = self.run_reports_js(['repClipText({clips: ["A.mp4", "B.mp4"]})', 'repClipText({clips: []})'])
        self.assertEqual(listed, "A.mp4; B.mp4")
        self.assertTrue(unlisted.startswith("Not recorded"))
        self.assertNotIn("none", unlisted.lower())

    def test_the_note_reads_three_ways_not_finished_no_note_written_or_the_note(self):
        open_, silent, written = self.run_reports_js(['repNoteText({done: null})', 'repNoteText({done: {note: ""}})', 'repNoteText({done: {note: "Restarted the player."}})'])
        self.assertEqual((open_, silent, written), ("Not finished yet.", "No note was written.", "Restarted the player."))

    def test_the_length_is_the_time_from_the_red_to_done_and_a_dash_when_it_could_not_be_measured(self):
        open_, timed, untimed = self.run_reports_js(['repLengthText({done: null})', 'repLengthText({done: {by: "Ada", after_s: 720}})', 'repLengthText({done: {by: "Ada", after_s: null}})'])
        self.assertEqual((open_, timed, untimed), ("-", "12m 00s", "-"))                       # never shown as zero

    def test_who_was_on_shift_is_a_list_or_nobody_never_blank(self):
        listed, nobody, missing = self.run_reports_js(['repOnShiftText({on_shift: ["Ada", "Kemi"]})', 'repOnShiftText({on_shift: []})', 'repOnShiftText({})'])
        self.assertEqual((listed, nobody, missing), ("Ada, Kemi", "Nobody", "Nobody"))

    def test_a_bar_is_as_long_as_its_share_of_the_longest_and_any_failure_is_a_visible_sliver(self):
        widths = self.run_reports_js(['repBarPct(10, 10)', 'repBarPct(5, 10)', 'repBarPct(0, 10)', 'repBarPct(1, 100)', 'repBarPct(3, 0)'])
        self.assertEqual(widths, [100, 50, 0, 4, 0])

    def test_the_rate_per_24_hours_is_a_dash_when_there_was_too_little_time_on_shift_to_count(self):
        shown = self.run_reports_js(['repPerDayText({per_day: 2.5})', 'repPerDayText({per_day: null})', 'repPerDayText({})', 'repPerDayText({per_day: 0})'])
        self.assertEqual(shown, ["2.5", "-", "-", "0"])

    def test_the_facts_come_in_the_order_he_reads_them_with_every_gap_said_plainly(self):
        facts = dict(self.run_reports_js([f"repFacts({self.REPORT})"])[0])
        self.assertEqual(list(facts), ["What went red", "Clip playing", "Went red", "On shift when it went red", "Held by", "On it", "Finished", "Cause found", "What they did", "What they wrote"])
        self.assertEqual((facts["Cause found"], facts["What they did"]), ("The player stopped or crashed", "Restarted the player"))
        self.assertEqual(facts["What went red"], "Process Missing (latest: Off Air)")
        self.assertEqual(facts["Clip playing"], "Evening News.mp4")
        self.assertEqual(facts["Held by"], "Ada, Kemi")
        self.assertEqual(facts["On shift when it went red"], "Nobody")                          # this sample carries no shift list: said as Nobody, never left blank
        self.assertIn("(1m 30s after the red)", facts["On it"])
        self.assertIn("(12m 00s after the red)", facts["Finished"])
        self.assertEqual(facts["What they wrote"], "Restarted the player.")

    def test_a_failure_nobody_touched_says_so_in_each_line(self):
        bare = '{fid: "f2", playout: "SITE-A", cause: "Off Air", latest_cause: "Off Air", alarms: 1, red_at: "2026-11-16T01:21:00+00:00", last_alarm_at: "2026-11-16T01:21:00+00:00", clips: [], assigned: [], on_it: [], status: "open", done: null}'
        facts = dict(self.run_reports_js([f"repFacts({bare})"])[0])
        self.assertEqual(facts["Held by"], "Nobody")
        self.assertEqual(facts["On it"], "Nobody said they were on it")
        self.assertEqual(facts["Finished"], "Not finished yet")
        self.assertEqual((facts["Cause found"], facts["What they did"]), ("Not finished yet.", "Not finished yet."))
        self.assertEqual(facts["What went red"], "Off Air")                                   # no "(latest: ...)" when it never changed
        self.assertTrue(facts["Clip playing"].startswith("Not recorded"))

    def test_times_are_shown_in_new_york_and_in_abuja_whatever_zone_the_browser_is_in(self):
        new_york, both, junk = self.run_reports_js(['repClock("2026-11-16T01:21:00+00:00", "America/New_York")', 'repTimes("2026-11-16T01:21:00+00:00")', 'repClock("not a time", "Africa/Lagos")'])
        self.assertEqual(new_york, "Sun, Nov 15, 8:21 PM")
        self.assertIn("New York", both)
        self.assertIn("2:21 AM WAT", both)
        self.assertEqual(junk, "?")

    def test_a_press_dated_before_the_red_has_no_made_up_delay(self):
        text = self.run_reports_js(['repAfter(null)', 'repAfter(undefined)', 'repAfter(0)'])
        self.assertEqual(text[0:2], ["", ""])
        self.assertEqual(text[2], " (0s after the red)")

    def test_it_is_built_with_text_only_and_asks_only_its_own_endpoint(self):
        for name in ("renderReports", "repFacts", "loadReports", "renderIncidentGroups", "repItem", "repGroup"):
            self.assertNotIn("innerHTML", self.body(name), name)
        self.assertIn('"/control/panel/reports?days="', self.PAGE)
        self.assertIn('id="rep-groups"', self.PAGE)                                              # the incidents are drawn into category folds (2026-11-22), no longer a ten-column table
        self.assertIn("encodeURIComponent(document.getElementById(\"rep-days\").value)", self.body("loadReports"))

    def test_the_cause_staff_found_is_on_the_incident_card_and_in_its_details(self):
        self.assertIn("Cause found", self.body("repItem"))                                       # the card says it (2026-11-22: cards by category replaced the table's Cause found column)
        self.assertIn('["Cause found", repAnswerText(report, "cause")]', self.body("repFacts"))

    def test_an_opened_incident_stays_open_when_the_list_is_redrawn_and_the_toggle_is_a_native_one(self):
        body = self.body("repItem")
        self.assertIn("more.open = repOpen[report.fid] === true;", body)
        self.assertIn('el("details", undefined, "rep-more")', body)                              # a native details element: its open state is announced by the browser, not only drawn

    def test_the_chart_draws_a_bar_for_every_person_with_a_label_a_screen_reader_can_use(self):
        body = self.body("repChart")
        self.assertIn("repBarPct(person.failures, top)", body)
        self.assertIn('track.setAttribute("role", "img")', body)
        self.assertIn("began during their shifts", body)
        self.assertNotIn("innerHTML", body)

    def test_the_page_says_how_to_read_the_chart_fairly(self):
        self.assertIn("Hours on shift differ: compare the per-24-hours column too.", self.PAGE)
        self.assertIn("so two people on together share it", self.PAGE)

    def test_a_read_that_fails_says_so_instead_of_showing_an_empty_list(self):
        self.assertIn("The reports could not be read just now.", self.body("loadReports"))


class PanelPageTests(unittest.TestCase):
    PAGE = access.panel_page()

    def test_the_four_buttons_and_their_wording(self):
        for text in ("Switch access OFF", "Switch access ON", "Use Core", "Use the VPS", "Log out"):
            self.assertIn(text, self.PAGE)

    def test_switching_off_asks_first(self):
        self.assertIn("confirm(", self.PAGE)
        self.assertIn("everyone except you", self.PAGE)

    def test_it_talks_only_to_its_own_site_and_the_four_known_paths(self):
        for path in ('"/control/panel/state"', '"/control/panel/act"', '"/control/logout"', '"/control/login"'):
            self.assertIn(path, self.PAGE)
        self.assertNotIn("http://", self.PAGE)
        self.assertNotIn("https://", self.PAGE)
        self.assertNotIn("<form", self.PAGE.lower())
        # Nothing secret is kept in the browser: the session cookie is HttpOnly and the page holds no secret. The one thing it does keep is the time of the last touch (a number, shared between
        # tabs for the idle log-out of 2026-11-18), under one fixed key and only inside the idle block.
        block = self.PAGE[self.PAGE.index("// ==== Idle log-out (begin)"):self.PAGE.index("// ==== Idle log-out (end)")]
        self.assertNotIn("localStorage", self.PAGE.replace(block, ""))
        self.assertEqual(re.findall(r'IDLE_STORE = "([^"]+)"', block), ["wd_last_touch"])
        self.assertEqual(block.count("localStorage.setItem("), 1)                                    # one write, and it is the time of the touch under that one key
        self.assertIn("localStorage.setItem(IDLE_STORE, String(now))", block)
        for path in ('"/control/session/renew"', '"/control/session/end"'):
            self.assertIn(path, block)

    def test_it_sends_the_four_actions_the_server_understands(self):
        for action in ("off", "on", "use_core", "use_vps"):
            self.assertIn(f'"{action}"', self.PAGE)

    def test_it_shows_which_nodes_are_up_and_the_studios_side_by_side(self):
        for text in ("node-strip", "sending alerts", "heard", "studios"):                       # the Nodes card with Access, Preferred and Alerting now boxes was removed on 2026-11-23: the Controls card shows them
            self.assertIn(text, self.PAGE)

    def test_a_refused_session_sends_the_person_back_to_the_login(self):
        self.assertIn("401", self.PAGE)

    def test_it_is_self_contained_small_ascii_and_accessible(self):
        self.assertTrue(self.PAGE.isascii())
        self.assertNotIn(chr(0x2014), self.PAGE)
        self.assertLess(len(self.PAGE.encode("utf-8")), 145000)       # was 135000 before the lively icons, the row cards and the animated dog (about 11 KB, the dog is in both pages), 120000 before the glass Staff cards and the Latency key figures and studio cards (about 12 KB, super user page only: the admin's page does not carry them), 110000 before the People and Finished cards and the incident categories (about 14 KB between them), 100000 before the Maintenance card (about 6 KB of markup, style and script, super user page only), 64000 before the redesign of 2026-11-16 (its own stylesheet, icons, the report chart), 40000 before the control pairs and the Incident reports section (2026-11-16), 16000 before the Staff section (about 3 KB of markup and 8 KB of script), 24000 before the AV matrix card (about 8 KB) was added
        for text in ("<!doctype html>", '<html lang="en">', 'name="viewport"', "<main", "<h1", ":focus-visible", 'aria-live="polite"', "prefers-reduced-motion", "noindex"):
            self.assertIn(text, self.PAGE)

    def test_there_is_a_way_back_to_the_dashboard(self):
        self.assertRegex(self.PAGE, r'<a class="btn" href="/">Back to the dashboard</a>')
        self.assertIn('id="out"', self.PAGE)                                                    # and the log-out button sits beside it in the top bar

    def test_every_button_is_a_real_button_with_a_big_touch_target(self):
        self.assertEqual(self.PAGE.count("<button"), 11)      # the five old buttons, plus Add person and Reset password, plus the AV matrix card Refresh, the Encoders Refresh and the Incident reports Refresh, plus "Stay signed in" of the idle warning (the rest builds its buttons in script)
        self.assertIn("min-height:48px", self.PAGE.replace(" ", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
