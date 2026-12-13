# File:         test_idle_logout.py
# Purpose:      Tests of the automatic log-out of the super user and of an admin after three minutes without a touch (his request, 2026-11-18). Four things are proven: the two kinds of session
#               really last three minutes (a staff person's long shift session is untouched); the renew door gives a fresh three minutes to exactly those two and to nobody else, and never
#               ends other people's sessions; the end door only removes the caller's own cookies; and the control page carries a script that warns for the last 30 seconds, renews only when
#               a person really touches the page, and sends the person to the DASHBOARD when the time is up. The rules of that script run in Node.
# Inputs:       The listener module, the page text, Node (as the other page tests use it). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py, control_access.py, staff.py; ops/test_admin_wiring.py for the shared wiring.
"""Run: python ops/test_idle_logout.py"""
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_admin_wiring as taw  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

listener, access, staff = taw.listener, taw.access, taw.staff
WHO, PASSWORD = taw.tcw.WHO, taw.tcw.PASSWORD
MAIN_DOOR, DOOR = taw.MAIN_DOOR, taw.DOOR
ADMIN_LONG_WORDS = taw.LONG_PASSWORD
IDLE = 180
STAFF_LONG_SHIFT = 48 * 3600


def max_age(reply) -> int:
    return int(re.search(r"Max-Age=(\d+)", reply.headers["Set-Cookie"]).group(1))


def sets_a_cookie(reply) -> bool:
    return bool(reply.headers) and "Set-Cookie" in reply.headers


class Base(taw.AdminBase):
    def super_sign_in(self):
        reply = self.sign_in(WHO, PASSWORD, door=MAIN_DOOR)
        self.assertEqual(reply.status_code, 200, reply.content)
        return reply

    def renew(self, cookie=None, same_site=True, door=MAIN_DOOR):
        return taw.run(listener.control_session_renew(taw.jreq({}, cookie=cookie, same_site=same_site, door=door)))

    def end(self, cookie=None, same_site=True, door=MAIN_DOOR):
        return taw.run(listener.control_session_end(taw.jreq({}, cookie=cookie, same_site=same_site, door=door)))


# ---- 1. How long a session lasts ----------------------------------------------------------------------------------------------------------------------
class SessionLengthTests(Base):
    def test_the_super_user_session_lasts_three_minutes(self):
        self.assertEqual(listener.IDLE_SESSION_SECONDS, IDLE)
        self.assertEqual(listener.CONTROL_SESSION_SECONDS, IDLE)
        self.assertEqual(max_age(self.super_sign_in()), IDLE)

    def test_an_admin_session_lasts_three_minutes_on_every_door(self):
        self.make_admin()
        for door in (MAIN_DOOR, None, DOOR):
            with self.subTest(door=door):
                self.assertEqual(max_age(self.sign_in("ada", ADMIN_LONG_WORDS, door=door)), IDLE)

    def test_the_admin_token_itself_expires_after_three_minutes_not_only_the_cookie(self):
        self.make_admin()
        cookie = self.admin_cookie()
        token = cookie.split("=", 1)[1]
        now = datetime.now(timezone.utc)
        state = self.state()
        self.assertEqual(staff.verify_session(listener.CONTROL_KEY, token, now + timedelta(seconds=IDLE - 20), state), "ada")
        self.assertIsNone(staff.verify_session(listener.CONTROL_KEY, token, now + timedelta(seconds=IDLE + 20), state))

    def test_a_staff_person_keeps_the_long_shift_session(self):
        self.add("kemi")
        self.assertEqual(max_age(self.sign_in("kemi", taw.tsw.STAFF_PASSWORD)), STAFF_LONG_SHIFT)

    def test_an_admin_who_changes_their_own_password_keeps_the_short_session(self):
        self.make_admin()
        cookie = self.admin_cookie()
        reply = taw.run(listener.staff_act(taw.jreq({"action": "change_password", "current": ADMIN_LONG_WORDS, "new": "a brand new long password 7"}, cookie=cookie, door=MAIN_DOOR)))
        if reply.status_code == 200 and "Set-Cookie" in reply.headers:                  # where an admin may use this door, the new cookie is the short one too
            self.assertEqual(max_age(reply), IDLE)


# ---- 2. Renewing -------------------------------------------------------------------------------------------------------------------------------------------
class RenewTests(Base):
    def test_the_super_user_gets_a_fresh_three_minutes_and_nothing_else_changes(self):
        cookie = f"{listener.CONTROL_COOKIE}=" + self.super_sign_in().headers["Set-Cookie"].split("=", 1)[1].split(";")[0]
        generation = listener.CONTROL["session_gen"]
        reply = self.renew(cookie)
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(max_age(reply), IDLE)
        self.assertTrue(reply.headers["Set-Cookie"].startswith(listener.CONTROL_COOKIE + "="))
        self.assertEqual(listener.CONTROL["session_gen"], generation)                       # nobody else is signed out by this

    def test_an_admin_gets_a_fresh_three_minutes_in_the_staff_cookie(self):
        self.make_admin()
        reply = self.renew(self.admin_cookie())
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(max_age(reply), IDLE)
        self.assertTrue(reply.headers["Set-Cookie"].startswith(listener.STAFF_COOKIE + "="))

    def test_the_renewed_admin_cookie_still_belongs_to_the_same_person(self):
        self.make_admin()
        reply = self.renew(self.admin_cookie())
        who = staff.verify_session(listener.CONTROL_KEY, reply.headers["Set-Cookie"].split(";")[0].split("=", 1)[1], datetime.now(timezone.utc), self.state())
        self.assertEqual(who, "ada")

    def test_a_staff_person_cannot_use_it_to_stretch_a_session(self):
        self.add("kemi")
        cookie = self.staff_cookie("kemi", taw.tsw.STAFF_PASSWORD)
        for door in (MAIN_DOOR, DOOR):                                                      # the staff door is the only place a staff cookie counts at all
            with self.subTest(door=door):
                reply = self.renew(cookie, door=door)
                self.assertEqual(reply.status_code, 401)
                self.assertFalse(sets_a_cookie(reply))

    def test_nobody_signed_in_gets_nothing(self):
        reply = self.renew(None)
        self.assertEqual(reply.status_code, 401)
        self.assertFalse(sets_a_cookie(reply))

    def test_an_admin_who_was_demoted_is_not_renewed(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.assertEqual(self.panel({"action": "make_staff", "username": "ada"}).status_code, 200)
        self.assertEqual(self.renew(cookie).status_code, 401)

    def test_a_forged_cross_site_request_is_refused(self):
        self.make_admin()
        reply = self.renew(self.admin_cookie(), same_site=False)
        self.assertNotEqual(reply.status_code, 200)
        self.assertFalse(sets_a_cookie(reply))

    def test_it_is_not_there_while_the_control_door_is_off(self):
        saved = listener.CONTROL_KEY
        listener.CONTROL_KEY = ""
        try:
            self.assertEqual(self.renew(None).status_code, 404)
        finally:
            listener.CONTROL_KEY = saved


# ---- 3. Ending the caller's own session --------------------------------------------------------------------------------------------------------------------
class EndTests(Base):
    def test_the_super_user_cookie_is_emptied_and_nobody_elses_session_ends(self):
        cookie = f"{listener.CONTROL_COOKIE}=" + self.super_sign_in().headers["Set-Cookie"].split("=", 1)[1].split(";")[0]
        generation = listener.CONTROL["session_gen"]
        reply = self.end(cookie)
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(reply.headers["Set-Cookie"].startswith(listener.CONTROL_COOKIE + "=;"))
        self.assertEqual(max_age(reply), 0)
        self.assertEqual(listener.CONTROL["session_gen"], generation)

    def test_an_admins_staff_cookie_is_emptied(self):
        self.make_admin()
        reply = self.end(self.admin_cookie())
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(reply.headers["Set-Cookie"].startswith(listener.STAFF_COOKIE + "=;"))
        self.assertEqual(max_age(reply), 0)

    def test_without_a_valid_session_there_is_nothing_to_empty_and_nothing_is_set(self):
        reply = self.end(None)
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(sets_a_cookie(reply))

    def test_a_staff_persons_cookie_is_left_alone(self):
        self.add("kemi")
        reply = self.end(self.staff_cookie("kemi", taw.tsw.STAFF_PASSWORD))
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(sets_a_cookie(reply))

    def test_a_forged_cross_site_request_is_refused(self):
        self.assertNotEqual(self.end(None, same_site=False).status_code, 200)

    def test_it_is_not_there_while_the_control_door_is_off(self):
        saved = listener.CONTROL_KEY
        listener.CONTROL_KEY = ""
        try:
            self.assertEqual(self.end(None).status_code, 404)
        finally:
            listener.CONTROL_KEY = saved


# ---- 4. The page ---------------------------------------------------------------------------------------------------------------------------------------------
SUPER_PAGE = access.panel_page()
ADMIN_PAGE = access.panel_page(admin_name="Ada")


def pure(page, name, expression):
    constants = re.search(r"var IDLE_LIMIT_MS = [^;]*;", page).group(0)                      # the rules use the page's own numbers
    return tsc.node_eval(constants + "\n" + tsp.function_body(page, name), [expression])[0]


class PageTests(unittest.TestCase):
    def test_both_pages_carry_the_same_idle_script_with_the_agreed_numbers(self):
        for page in (SUPER_PAGE, ADMIN_PAGE):
            self.assertIn("IDLE_LIMIT_MS = 180000", page)
            self.assertIn("IDLE_WARN_MS = 30000", page)
            self.assertIn("/control/session/renew", page)
            self.assertIn("/control/session/end", page)
            for event in ("pointerdown", "keydown", "touchstart", "wheel"):
                self.assertIn(f'"{event}"', page)
            self.assertNotIn('"mousemove"', page)                                            # a bumped desk must not keep a signed-in session alive

    def test_the_warning_is_an_announced_message_with_a_stay_signed_in_button_a_keyboard_user_can_reach(self):
        for page in (SUPER_PAGE, ADMIN_PAGE):
            self.assertRegex(page, r'<div id="idle-warning"[^>]*role="alert"[^>]*hidden')
            self.assertRegex(page, r'<button id="idle-stay" type="button">Stay signed in</button>')
            self.assertIn("min-height:48px", page.replace(" ", ""))

    def test_the_countdown_numbers_are_hidden_from_screen_readers_so_the_message_is_read_once(self):
        self.assertRegex(SUPER_PAGE, r'<b id="idle-left" aria-hidden="true">')

    def test_the_destination_is_the_nodes_own_dashboard_unless_a_plain_https_address_is_given(self):
        self.assertIn('HOME_URL = "/"', SUPER_PAGE)
        page = access.panel_page(home_url="https://watchdog.example.org/")
        self.assertIn('HOME_URL = "https://watchdog.example.org/"', page)
        for bad in ("javascript:alert(1)", "http://watchdog.example.org/", 'https://x"y', "//evil.example.org", "", None, 7):
            with self.subTest(bad):
                self.assertIn('HOME_URL = "/"', access.panel_page(home_url=bad))

    def test_a_refused_request_inside_the_page_sends_the_person_to_the_dashboard_not_the_sign_in_page(self):
        for page in (SUPER_PAGE, ADMIN_PAGE):
            body = tsp.function_body(page, "api")
            self.assertIn("location.replace(HOME_URL)", body)
            self.assertNotIn('"/control/login"', body)

    def test_the_manual_log_out_still_goes_to_the_sign_in_page(self):
        self.assertIn('location.href = "/control/login"', SUPER_PAGE)
        self.assertIn('location.href = "/control/login"', ADMIN_PAGE)

    def test_the_script_writes_text_only(self):
        block = SUPER_PAGE[SUPER_PAGE.index("// ==== Idle log-out (begin)"):SUPER_PAGE.index("// ==== Idle log-out (end)")]
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(forbidden, block, forbidden)

    def test_the_server_gives_the_staff_door_the_public_dashboard_and_every_other_door_its_own(self):
        class Wiring(taw.AdminBase):
            def runTest(self):
                pass
        probe = Wiring()
        probe.setUp()
        try:
            main_page = taw.run(listener.control_panel(taw.greq(cookie=probe.super_cookie(), door=MAIN_DOOR))).content
            door_page = taw.run(listener.control_panel(taw.greq(cookie=probe.super_cookie(), door=DOOR))).content
        finally:
            probe.tearDown()
        main_page = main_page.decode("utf-8") if isinstance(main_page, bytes) else main_page
        door_page = door_page.decode("utf-8") if isinstance(door_page, bytes) else door_page
        self.assertIn('HOME_URL = "/"', main_page)
        self.assertIn(f'HOME_URL = "{listener.DASHBOARD_URL}"', door_page)


# ---- 5. The rules, run in Node -----------------------------------------------------------------------------------------------------------------------------
class RuleTests(unittest.TestCase):
    def test_what_is_left_counts_from_the_latest_touch_in_this_tab_or_any_other(self):
        for now, mine, stored, want in ((1000000, 1000000, 0, 180000), (1000000, 900000, 0, 80000), (1000000, 900000, 990000, 170000), (1000000, 0, 0, -820000)):
            self.assertEqual(pure(SUPER_PAGE, "idleLeft", f"idleLeft({now}, {mine}, {stored})"), want, (now, mine, stored))

    def test_the_warning_shows_for_the_last_thirty_seconds_only_and_the_end_comes_at_zero(self):
        for left, want in ((180000, "calm"), (30001, "calm"), (30000, "warn"), (1, "warn"), (0, "end"), (-5, "end")):
            self.assertEqual(pure(SUPER_PAGE, "idlePhase", f"idlePhase({left})"), want, left)

    def test_a_renewal_is_asked_for_at_most_once_in_ten_seconds(self):
        for now, last, want in ((100000, 100000, False), (109999, 100000, False), (110000, 100000, True), (500000, 100000, True)):
            self.assertEqual(pure(SUPER_PAGE, "idleShouldRenew", f"idleShouldRenew({now}, {last})"), want, (now, last))

    def test_the_countdown_is_whole_seconds_rounded_up_and_never_negative(self):
        for left, want in ((30000, 30), (29001, 30), (29000, 29), (1, 1), (0, 0), (-500, 0)):
            self.assertEqual(pure(SUPER_PAGE, "idleSeconds", f"idleSeconds({left})"), want, left)


if __name__ == "__main__":
    unittest.main(verbosity=1)
