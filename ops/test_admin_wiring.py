# File:         test_admin_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES the admin (supervisor) role: how an admin signs in (from any device, with a long password), what each door gives an admin,
#               what an admin can never do, and that deleting, disabling or demoting a person ends every bit of their access at once.
# Inputs:       None (a throwaway database, a fake matrix, a fake encoder link, a fake other node, made-up requests). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_control_wiring.py loads it), staff.py, control_access.py; ops/test_staff_wiring.py (helpers),
#               ops/matrix_fixtures.py and ops/encoder_fixtures.py.
"""Run: python ops/test_admin_wiring.py

What is proven here, in plain words (the unpublished design notes part 19): the super user makes an active staff person an admin from the Staff section; an admin signs in on the SAME page as
everyone, from ANY device (the one thing a staff person may not do), and lands on a smaller control page. An admin may read the incident reports and status, start and finish their OWN
shift, switch the AV matrix and restart an encoder (their name is in the log). An admin can never add, reset, disable, delete, assign or change a role, and cannot switch access or the
node. Outside the office an admin needs a long password; a staff person's sign-in outside the office stays refused before any password is looked at. Deleting, disabling or demoting an
admin ends their access on the very next request, and the open page signs itself out.
"""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as efx  # noqa: E402
import matrix_fixtures as mfx  # noqa: E402
import test_control_wiring as tcw  # noqa: E402
import test_staff_wiring as tsw  # noqa: E402

listener, access, control, staff = tsw.listener, tsw.access, tcw.control, tsw.staff
run, WHO, KEY = tsw.run, tsw.WHO, tsw.KEY
DOOR, MAIN_DOOR = tsw.DOOR, tsw.MAIN_DOOR
jreq, greq = tsw.jreq, tsw.greq
STAFF_PASSWORD, OTHER_PASSWORD = tsw.STAFF_PASSWORD, tsw.OTHER_PASSWORD
LONG_PASSWORD = "an admin pass of length"          # 23 characters: long enough to sign in from outside the office
SHORT_PASSWORD = "a staff pass 1"                  # 14 characters is long enough; the next one is the short case
FOUR_DIGITS = "4821"
FIXED = ("MATRIX_SWITCHER", "_matrix_rate", "ENCODER_RESTARTER", "_encoder_rate", "send_plain_mail", "IS_STANDBY", "NODE")


class AdminBase(tsw.StaffWiring):
    def setUp(self):
        super().setUp()
        self.saved_admin = {name: getattr(listener, name) for name in FIXED}
        self.fake_matrix = mfx.FakeMatrix(mfx.LIVE_ROUTING)
        listener.MATRIX_SWITCHER = mfx.matrix.Switcher(self.fake_matrix, sleep=lambda seconds: None)
        listener._matrix_rate = listener.VisitorRate(60)
        self.link = efx.FakeLink()
        listener.ENCODER_RESTARTER = efx.encoders.Restarter(self.link, efx.encoders.Settings("admin", "not-a-real-password"))
        listener._encoder_rate = listener.VisitorRate(60)
        listener.send_plain_mail = lambda *args, **kwargs: None
        listener.IS_STANDBY, listener.NODE = False, control.CORE
        self.peer_calls = []

    def tearDown(self):
        for name, value in self.saved_admin.items():
            setattr(listener, name, value)
        super().tearDown()

    # ---- helpers
    def make_admin(self, name="ada", password=LONG_PASSWORD):
        """A staff person who really is an admin: added, given a long password, promoted by the super user through the panel."""
        if name not in self.state()["people"]:
            self.add(name, password=password)
        reply = self.panel({"action": "make_admin", "username": name})
        self.assertEqual(reply.status_code, 200, reply.content)
        return reply

    def admin_cookie(self, name="ada", password=LONG_PASSWORD, door=MAIN_DOOR):
        reply = self.sign_in(name, password, door=door)
        self.assertEqual(reply.status_code, 200, reply.content)
        return self.cookie_of(reply)

    def me(self, cookie, door=MAIN_DOOR):
        return run(listener.control_panel_me(greq(cookie=cookie, door=door)))

    def rows(self):
        return list(self.state()["people"]), len(run(listener._staff_rows()))

    def standby(self, peer):
        listener.IS_STANDBY, listener.NODE, listener.MATRIX_SWITCHER, listener.ENCODER_RESTARTER = True, control.VPS, None, None

        def fake_peer(method, path, payload=None, timeout=10):
            self.peer_calls.append((method, path, payload, timeout))
            return peer(method, path, payload)
        listener._peer_request = fake_peer


class MakingAnAdminTests(AdminBase):
    def test_the_super_user_makes_and_unmakes_an_admin_from_the_staff_panel(self):
        self.add("ada")
        reply = self.panel({"action": "make_admin", "username": "ada"})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual({p["username"]: p["role"] for p in reply.content["people"]}, {"ada": "admin"})
        reply = self.panel({"action": "make_staff", "username": "ada"})
        self.assertEqual({p["username"]: p["role"] for p in reply.content["people"]}, {"ada": "staff"})

    def test_a_role_press_for_nobody_or_for_the_wrong_state_changes_nothing(self):
        self.add("ada")
        before = self.rows()
        for payload in ({"action": "make_admin", "username": "ghost"}, {"action": "make_admin"}, {"action": "make_staff", "username": "ada"}, {"action": "make_admin", "username": ["ada"]}):
            with self.subTest(payload=payload):
                self.assertEqual(self.panel(payload).status_code, 400)
        self.assertEqual(self.rows(), before)

    def test_a_staff_person_cannot_make_anyone_an_admin_not_even_themselves(self):
        self.add("ada")
        self.add("kemi")
        cookie = self.staff_cookie("ada")
        for payload in ({"action": "make_admin", "username": "ada"}, {"action": "make_admin", "username": "kemi"}):
            self.assertEqual(run(listener.control_panel_staff_act(jreq(payload, cookie=cookie))).status_code, 401)
            self.assertEqual(self.act(cookie, payload).status_code, 400)             # the staff page's own door does not know the action
        self.assertFalse(any(staff.is_admin(self.state(), name) for name in ("ada", "kemi")))


class AdminSignInTests(AdminBase):
    def test_an_admin_signs_in_from_any_device_and_is_sent_to_the_control_page(self):
        self.make_admin()
        for door in (MAIN_DOOR, None, DOOR):
            with self.subTest(door=door):
                reply = self.sign_in("ada", LONG_PASSWORD, door=door)
                self.assertEqual(reply.status_code, 200, reply.content)
                self.assertEqual(reply.content["next"], "/control/panel")
                self.assertIn(listener.STAFF_COOKIE + "=", reply.headers["Set-Cookie"])

    def test_a_staff_person_still_lands_on_the_staff_page_at_the_door(self):
        self.add("kemi")
        reply = self.sign_in("kemi", STAFF_PASSWORD, door=DOOR)
        self.assertEqual((reply.status_code, reply.content["next"]), (200, "/staff"))

    def test_outside_the_office_a_staff_sign_in_is_still_refused_before_any_password_is_looked_at(self):
        self.add("kemi")
        right, wrong, unknown = self.sign_in("kemi", STAFF_PASSWORD, door=MAIN_DOOR), self.sign_in("kemi", "not the password 99", door=MAIN_DOOR), self.sign_in("nobody", "whatever pass", door=MAIN_DOOR)
        self.assertEqual((right.status_code, wrong.status_code, unknown.status_code), (403, 403, 403))
        self.assertEqual(right.content, wrong.content)
        self.assertEqual(right.content, unknown.content)
        self.assertNotIn("Set-Cookie", right.headers or {})

    def test_a_person_who_is_no_longer_an_admin_is_a_plain_staff_person_outside_the_office(self):
        self.make_admin()
        self.panel({"action": "make_staff", "username": "ada"})
        self.assertEqual(self.sign_in("ada", LONG_PASSWORD, door=MAIN_DOOR).status_code, 403)
        self.assertEqual(self.sign_in("ada", LONG_PASSWORD, door=DOOR).status_code, 200)       # at the office door they still sign in as staff

    def test_a_disabled_or_deleted_admin_cannot_sign_in_anywhere(self):
        for ending in ("disable_person", "delete_person"):
            with self.subTest(ending=ending):
                self.make_admin("ada" if ending == "disable_person" else "kemi")
                name = "ada" if ending == "disable_person" else "kemi"
                self.panel({"action": ending, "username": name})
                for door in (MAIN_DOOR, DOOR):
                    self.assertNotEqual(self.sign_in(name, LONG_PASSWORD, door=door).status_code, 200, (name, door))

    def test_outside_the_office_an_admin_needs_a_long_password(self):
        self.add("ada", password=FOUR_DIGITS)
        self.panel({"action": "make_admin", "username": "ada"})
        short = self.sign_in("ada", FOUR_DIGITS, door=MAIN_DOOR)
        self.assertEqual(short.status_code, 403)
        self.assertIn("12", short.content["error"])
        self.assertNotIn("Set-Cookie", short.headers or {})
        self.assertEqual(self.sign_in("ada", FOUR_DIGITS, door=DOOR).status_code, 200)        # at the office door the staff rule is unchanged

    def test_a_correct_but_short_password_is_not_a_guess_and_never_locks_the_admin(self):
        self.add("ada", password=FOUR_DIGITS)
        self.panel({"action": "make_admin", "username": "ada"})
        for _ in range(12):
            self.assertEqual(self.sign_in("ada", FOUR_DIGITS, door=MAIN_DOOR).status_code, 403)
        self.assertEqual(self.sign_in("ada", FOUR_DIGITS, door=DOOR).status_code, 200)

    def test_wrong_passwords_outside_the_office_are_counted_and_lock_the_name(self):
        self.make_admin()
        codes = [self.sign_in("ada", f"wrong pass number {n}", door=MAIN_DOOR).status_code for n in range(6)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5], 429)
        self.assertEqual(self.sign_in("ada", LONG_PASSWORD, door=MAIN_DOOR).status_code, 429)      # locked, even for the right password, like every name

    def test_nothing_is_signed_in_while_access_is_off(self):
        self.make_admin()
        self.switch_off()
        for door in (MAIN_DOOR, DOOR):
            reply = self.sign_in("ada", LONG_PASSWORD, door=door)
            self.assertEqual(reply.status_code, 403, door)
            self.assertNotIn("Set-Cookie", reply.headers or {})

    # ---- his rule of 2026-11-23: "when I turn off access, even admin should lose access, only the super user should have access"
    def admin_doors(self, cookie, door=MAIN_DOOR):
        """Every door an admin uses on the control page, as (name, status) while the given session is presented."""
        return {
            "me": self.me(cookie, door).status_code,
            "reports": run(listener.control_panel_reports(greq(cookie=cookie, door=door))).status_code,
            "matrix read": run(listener.matrix_panel_status(jreq(None, cookie=cookie, door=door))).status_code,
            "matrix press": run(listener.matrix_panel_switch(jreq({"preset": "backup"}, cookie=cookie, door=door))).status_code,
            "encoders": run(listener.encoder_panel_status(greq(cookie=cookie, door=door))).status_code,
            "shift": run(listener.control_panel_staff_act(jreq({"action": "start_shift"}, cookie=cookie, door=door))).status_code,
        }

    def test_a_signed_in_admin_loses_every_door_the_moment_access_is_switched_off_and_the_super_user_does_not(self):
        self.make_admin()
        cookie = self.admin_cookie()
        working = self.admin_doors(cookie)
        self.assertEqual(working["me"], 200, working)                                   # the control: before the switch the admin really is served
        self.assertEqual(working["reports"], 200, working)
        self.assertEqual(working["matrix read"], 200, working)
        self.switch_off()
        shut = self.admin_doors(cookie)
        self.assertEqual(shut["me"], 401, shut)                                         # "sign in first": the page returns to the dashboard, which shows the unavailable page
        self.assertEqual(shut["reports"], 401, shut)
        self.assertEqual(shut["shift"], 401, shut)
        self.assertEqual(shut["matrix read"], 404, shut)                                # the matrix door stays silent for anyone who may not use it
        self.assertEqual(shut["matrix press"], 404, shut)
        self.assertEqual(shut["encoders"], 404, shut)
        self.assertIsNone(run(listener._admin_caller(greq(cookie=cookie, door=MAIN_DOOR))))
        self.assertEqual(run(listener.control_panel(greq(cookie=cookie, door=MAIN_DOOR))).status_code, 302)      # the page itself goes to the sign-in, never the admin's smaller page
        self.assertEqual(run(listener.control_panel_reports(greq(cookie=self.super_cookie(), door=MAIN_DOOR))).status_code, 200)       # the super user keeps everything
        self.assertEqual(run(listener.matrix_panel_status(jreq(None, cookie=self.super_cookie(), door=MAIN_DOOR))).status_code, 200)

    def test_the_admin_is_served_again_when_access_is_switched_back_on(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.switch_off()
        self.assertEqual(self.me(cookie).status_code, 401)
        run(listener.control_panel_act(jreq({"action": "on"}, cookie=self.super_cookie(), door=MAIN_DOOR)))
        self.assertTrue(listener._access_on())
        self.assertEqual(self.me(cookie).status_code, 200)                              # nothing was deleted or demoted: their own session simply counts again

    def test_a_staff_cookie_on_the_door_counts_for_nothing_while_access_is_off(self):
        self.add("grace")
        cookie = self.staff_cookie("grace")
        self.assertEqual(run(listener._staff_caller(greq(cookie=cookie, door=DOOR))), "grace")
        self.switch_off()
        self.assertIsNone(run(listener._staff_caller(greq(cookie=cookie, door=DOOR))))

    def test_an_office_pass_holder_and_an_office_pc_are_shut_out_of_the_matrix_while_access_is_off(self):
        token = tcw.access.issue_pass(tcw.KEY, datetime.now(timezone.utc), 3600)
        pass_cookie = f"{listener.OFFICE_PASS_COOKIE}={token}"
        before = run(listener.matrix_panel_status(jreq(None, cookie=pass_cookie, door=MAIN_DOOR))).status_code
        self.assertEqual(before, 200)                                                   # the control: a pass holder is served while access is on
        self.switch_off()
        self.assertEqual(run(listener.matrix_panel_status(jreq(None, cookie=pass_cookie, door=MAIN_DOOR))).status_code, 404)
        self.assertEqual(run(listener.matrix_panel_switch(jreq({"preset": "backup"}, cookie=pass_cookie, door=MAIN_DOOR))).status_code, 404)
        self.assertEqual(self.fake_matrix.sent, [])                                     # nothing reached the matrix

    def test_an_admin_cookie_is_not_a_super_session_and_the_super_cookie_is_not_an_admin_one(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.assertFalse(listener._control_caller_is_super(greq(cookie=cookie)))
        self.assertIsNone(run(listener._admin_caller(greq(cookie=self.super_cookie()))))
        self.assertEqual(run(listener._admin_caller(greq(cookie=cookie))), "ada")


class AdminPageTests(AdminBase):
    def page(self, cookie=None, door=MAIN_DOOR):
        return run(listener.control_panel(greq(cookie=cookie, door=door)))

    def test_an_admin_gets_the_small_page_with_their_name_and_nothing_to_manage(self):
        self.make_admin("ada")
        reply = self.page(self.admin_cookie())
        self.assertEqual(reply.status_code, 200)
        html = reply.content
        self.assertIn("Ada", html)
        self.assertIn("admin", html.lower())
        for needle in ('id="core"', 'id="vps"', 'id="off"', 'id="on"', 'id="add-go"', 'id="reset-go"', 'id="people"', 'id="nodes"', 'id="studios"', 'id="latency"', "/control/panel/state",
                       "/control/panel/act", "add_person", "reset_password", "delete_person", "disable_person"):
            self.assertNotIn(needle, html, needle)
        for needle in ('id="reports"', 'id="encoders"', "/control/panel/me", "/staff/logout"):
            self.assertIn(needle, html, needle)

    def test_the_super_user_still_gets_the_whole_page(self):
        reply = self.page(self.super_cookie())
        self.assertEqual(reply.status_code, 200)
        for needle in ('id="core"', 'id="add-go"', 'id="people"', 'id="latency"', "/control/panel/state", "/control/logout", "make_admin", "make_staff", 'class="ppl-list"'):
            self.assertIn(needle, reply.content, needle)
        for needle in ("/control/panel/me", 'id="myshift"', "myshift-go", "<!--", "//@@"):          # nothing of the admin page, and no template marker left behind
            self.assertNotIn(needle, reply.content, needle)

    def test_the_admin_page_has_no_template_marker_left_behind_either(self):
        html = access.panel_page(admin_name="Ada")
        for needle in ("<!--SUPER", "<!--/SUPER", "<!--ADMIN", "<!--/ADMIN", "//@@", "__WHO__", "__MATRIX", "__ENCODERS"):
            self.assertNotIn(needle, html, needle)
        self.assertEqual(html.count('id="out"'), 1)

    def test_a_staff_person_a_stranger_and_a_demoted_admin_are_sent_to_the_sign_in_page(self):
        self.add("kemi")
        self.make_admin("ada")
        admin = self.admin_cookie()
        self.panel({"action": "make_staff", "username": "ada"})
        for cookie in (self.staff_cookie("kemi"), None, admin):
            for door in (MAIN_DOOR, DOOR):
                reply = self.page(cookie, door)
                self.assertEqual((reply.status_code, reply.headers["Location"]), (302, "/control/login"), (cookie, door))

    def test_the_page_carries_no_secret_and_the_name_cannot_inject_markup(self):
        self.add("ada", display="Ada", password=LONG_PASSWORD)
        self.panel({"action": "make_admin", "username": "ada"})
        self.assertNotIn("scrypt", self.page(self.admin_cookie()).content)
        self.assertEqual(access.panel_page(admin_name="<b>x</b>").count("<b>x</b>"), 0)


class AdminDoorsTests(AdminBase):
    """What an admin can reach, and (as important) what they cannot."""

    def setUp(self):
        super().setUp()
        self.make_admin("ada")
        self.cookie = self.admin_cookie("ada")

    def test_me_reports_the_admins_own_view_and_whether_a_matrix_exists(self):
        reply = self.me(self.cookie)
        self.assertEqual(reply.status_code, 200)
        data = reply.content
        self.assertEqual((data["ok"], data["role"], data["me"]["username"], data["me"]["display"]), (True, "admin", "ada", "Ada"))
        self.assertEqual(data["matrix"], {"available": True})
        for key in ("people", "slots"):
            self.assertNotIn(key, data)
        self.assertNotIn("scrypt", json.dumps(data))

    def test_me_is_for_admins_only_and_a_refusal_is_a_401_so_the_page_signs_out(self):
        self.add("kemi")
        for cookie in (self.staff_cookie("kemi"), None, self.super_cookie()):
            self.assertEqual(self.me(cookie).status_code, 401, cookie)

    def test_an_admin_reads_the_incident_reports(self):
        run(listener._send_red_alarm(self.endpoint()))
        reply = run(listener.control_panel_reports(greq(cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual((reply.status_code, reply.content["ok"], reply.content["total"]), (200, True, 1))

    def test_a_staff_person_still_gets_no_incident_reports(self):
        self.add("kemi")
        self.assertEqual(run(listener.control_panel_reports(greq(cookie=self.staff_cookie("kemi")))).status_code, 401)

    def test_an_admin_starts_and_finishes_only_their_own_shift(self):
        post = lambda payload: run(listener.control_panel_staff_act(jreq(payload, cookie=self.cookie, door=MAIN_DOOR)))      # noqa: E731
        reply = post({"action": "start_shift"})
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertTrue(reply.content["me"]["on_shift"])
        self.assertIn("ada", self.state()["shifts"])
        self.add("kemi")
        for payload in ({"action": "start_shift", "username": "kemi"}, {"action": "finish_shift", "username": "kemi"}):
            self.assertEqual(post(payload).status_code, 403, payload)
        self.assertNotIn("kemi", self.state()["shifts"])
        reply = post({"action": "finish_shift"})
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(reply.content["me"]["on_shift"])
        self.assertEqual(self.state()["shifts"], {})

    def test_an_admins_shift_start_hands_them_the_failures_nobody_held(self):
        run(listener._send_red_alarm(self.endpoint()))
        fid = next(iter(self.failures()))
        self.assertEqual(self.failures()[fid]["people"], [])
        reply = run(listener.control_panel_staff_act(jreq({"action": "start_shift"}, cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(self.failures()[fid]["people"], ["ada"])

    def test_an_admin_can_do_nothing_else_with_the_staff_buttons(self):
        self.add("kemi")
        run(listener._send_red_alarm(self.endpoint()))
        fid = next(iter(self.failures()))
        before = self.rows()
        refused = ({"action": "add_person", "username": "bob", "display": "Bob", "password": STAFF_PASSWORD}, {"action": "reset_password", "username": "kemi", "password": OTHER_PASSWORD},
                   {"action": "disable_person", "username": "kemi"}, {"action": "delete_person", "username": "kemi"}, {"action": "make_admin", "username": "kemi"},
                   {"action": "make_staff", "username": "ada"}, {"action": "assign", "fid": fid, "people": ["kemi"]}, {"action": "unassign", "fid": fid, "username": "kemi"},
                   {"action": "done", "fid": fid, "note": "x"})
        for payload in refused:
            with self.subTest(action=payload["action"]):
                reply = run(listener.control_panel_staff_act(jreq(payload, cookie=self.cookie, door=MAIN_DOOR)))
                self.assertEqual(reply.status_code, 403, reply.content)
        self.assertEqual(self.rows(), before)
        self.assertTrue(staff.is_admin(self.state(), "ada"))

    def test_an_admin_cannot_read_the_account_list_or_use_the_super_users_other_doors(self):
        before = self.rows()
        calls = (lambda: listener.control_panel_staff(greq(cookie=self.cookie, door=MAIN_DOOR)), lambda: listener.control_panel_state(greq(cookie=self.cookie, door=MAIN_DOOR)),
                 lambda: listener.control_panel_act(jreq({"action": "off"}, cookie=self.cookie, door=MAIN_DOOR)), lambda: listener.control_get(greq(cookie=self.cookie, door=MAIN_DOOR)),
                 lambda: listener.control_post(jreq({"access": "off"}, cookie=self.cookie, door=MAIN_DOOR)))
        for call in calls:
            self.assertIn(run(call()).status_code, (401, 403))
        self.assertTrue(listener._access_on())
        self.assertEqual(self.rows(), before)
        self.assertEqual(run(listener.control_panel_staff(greq(cookie=self.cookie, door=MAIN_DOOR))).status_code, 403)        # a clear refusal, not a sign-out

    def test_an_admin_switches_the_matrix_and_is_named_in_the_log(self):
        reply = run(listener.matrix_panel_status(jreq(None, cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual(reply.status_code, 200)
        reply = run(listener.matrix_panel_switch(jreq({"preset": "backup"}, cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual(reply.status_code, 200, reply.content)
        with listener.db() as conn:
            rows = mfx.matrix.recent(conn, 5)
        self.assertEqual((rows[0]["operator"], rows[0]["via"], rows[0]["preset"]), ("Ada", "admin-site", "backup"))

    def test_an_admin_restarts_an_encoder_and_is_named_in_the_log(self):
        reply = run(listener.encoder_panel_status(jreq(None, cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual(reply.status_code, 200)
        reply = run(listener.encoder_panel_restart(jreq({"encoder": "usa_backup", "confirm": True}, cookie=self.cookie, door=MAIN_DOOR)))
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(len(self.link.restarts), 1)
        with listener.db() as conn:
            rows = efx.encoders.recent(conn, 5)
        self.assertEqual((rows[0]["operator"], rows[0]["via"]), ("Ada", "admin-site"))

    def test_an_encoder_restart_still_needs_confirm_and_the_pages_own_site_for_an_admin(self):
        self.assertEqual(run(listener.encoder_panel_restart(jreq({"encoder": "usa_backup"}, cookie=self.cookie, door=MAIN_DOOR))).status_code, 400)
        self.assertEqual(run(listener.encoder_panel_restart(jreq({"encoder": "usa_backup", "confirm": True}, cookie=self.cookie, door=MAIN_DOOR, same_site=False))).status_code, 403)
        self.assertEqual(self.link.restarts, [])

    def test_a_staff_person_still_gets_nothing_from_the_matrix_off_the_door_or_the_encoders_anywhere(self):
        self.add("kemi")
        cookie = self.staff_cookie("kemi")
        self.assertEqual(run(listener.matrix_panel_status(jreq(None, cookie=cookie, door=MAIN_DOOR))).status_code, 404)
        self.assertEqual(run(listener.encoder_panel_status(jreq(None, cookie=cookie, door=MAIN_DOOR))).status_code, 404)
        self.assertEqual(run(listener.encoder_panel_status(jreq(None, cookie=cookie, door=DOOR))).status_code, 404)

    def test_the_admin_site_way_in_is_one_a_standby_may_relay(self):
        self.assertIn("admin-site", listener.MATRIX_VIA)
        self.assertIn("admin-site", listener.ENCODER_VIA)

    def test_on_the_standby_an_admin_press_is_relayed_with_their_name_and_way_in(self):
        self.standby(lambda method, path, payload: (200, {"ok": True, "state": "done", "message": "done", "status": {}}) if method == "POST" else (200, {"enabled": True, "encoders": []}))
        run(listener.matrix_panel_switch(jreq({"preset": "main"}, cookie=self.cookie, door=MAIN_DOOR)))
        run(listener.encoder_panel_restart(jreq({"encoder": "usa_backup", "confirm": True}, cookie=self.cookie, door=MAIN_DOOR)))
        posts = [call for call in self.peer_calls if call[0] == "POST"]
        self.assertEqual([(p[1], p[2]["operator"], p[2]["via"]) for p in posts], [("/control/matrix/switch", "Ada", "admin-site"), ("/control/encoders/restart", "Ada", "admin-site")])


class AccessEndsAtOnceTests(AdminBase):
    """His rule (2026-11-16): once the super user deletes (or disables, or demotes) anybody, every bit of their access is lost on the next request and the page signs out by itself."""

    def doors(self, cookie):
        """The status code of every door an admin cookie can try, in a fixed order."""
        return {"page": run(listener.control_panel(greq(cookie=cookie, door=MAIN_DOOR))).status_code,
                "me": self.me(cookie).status_code,
                "reports": run(listener.control_panel_reports(greq(cookie=cookie, door=MAIN_DOOR))).status_code,
                "shift": run(listener.control_panel_staff_act(jreq({"action": "start_shift"}, cookie=cookie, door=MAIN_DOOR))).status_code,
                "matrix": run(listener.matrix_panel_status(jreq(None, cookie=cookie, door=MAIN_DOOR))).status_code,
                "switch": run(listener.matrix_panel_switch(jreq({"preset": "main"}, cookie=cookie, door=MAIN_DOOR))).status_code,
                "encoders": run(listener.encoder_panel_status(jreq(None, cookie=cookie, door=MAIN_DOOR))).status_code,
                "restart": run(listener.encoder_panel_restart(jreq({"encoder": "usa_backup", "confirm": True}, cookie=cookie, door=MAIN_DOOR))).status_code}

    def test_while_they_are_an_admin_every_door_opens(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.assertEqual(self.doors(cookie), {"page": 200, "me": 200, "reports": 200, "shift": 200, "matrix": 200, "switch": 200, "encoders": 200, "restart": 200})

    def test_deleting_an_admin_closes_every_door_at_once_and_the_page_is_told_to_sign_out(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.assertEqual(self.me(cookie).status_code, 200)
        self.panel({"action": "delete_person", "username": "ada"})
        closed = self.doors(cookie)
        self.assertEqual(closed, {"page": 302, "me": 401, "reports": 401, "shift": 401, "matrix": 404, "switch": 404, "encoders": 404, "restart": 404})

    def test_disabling_an_admin_does_the_same(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.panel({"action": "disable_person", "username": "ada"})
        self.assertEqual(self.doors(cookie), {"page": 302, "me": 401, "reports": 401, "shift": 401, "matrix": 404, "switch": 404, "encoders": 404, "restart": 404})

    def test_resetting_an_admins_password_ends_their_sessions_too(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.panel({"action": "reset_password", "username": "ada", "password": OTHER_PASSWORD})
        self.assertEqual(self.me(cookie).status_code, 401)

    def test_demoting_an_admin_closes_the_admin_doors_and_leaves_them_a_staff_session(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.panel({"action": "make_staff", "username": "ada"})
        self.assertEqual(self.doors(cookie), {"page": 302, "me": 401, "reports": 401, "shift": 401, "matrix": 404, "switch": 404, "encoders": 404, "restart": 404})
        self.assertEqual(run(listener._staff_caller(greq(cookie=cookie, door=DOOR))), "ada")        # still a valid staff cookie at the office door

    def test_an_admin_made_again_under_the_same_name_does_not_inherit_the_old_cookie(self):
        self.make_admin()
        cookie = self.admin_cookie()
        self.panel({"action": "delete_person", "username": "ada"})
        self.add("ada", password=LONG_PASSWORD)
        self.panel({"action": "make_admin", "username": "ada"})
        self.assertEqual(self.me(cookie).status_code, 401)                                  # a new account, a new password hash: the old cookie is dead
        self.assertEqual(self.me(self.admin_cookie()).status_code, 200)

    def test_deleting_the_other_admin_does_not_touch_this_one(self):
        self.make_admin("ada")
        self.make_admin("kemi")
        ada, kemi = self.admin_cookie("ada"), self.admin_cookie("kemi")
        self.panel({"action": "delete_person", "username": "kemi"})
        self.assertEqual((self.me(ada).status_code, self.me(kemi).status_code), (200, 401))

    def test_a_row_from_the_other_node_ends_access_the_same_way(self):
        self.make_admin()
        cookie = self.admin_cookie()
        row = staff.make_row("person_deleted", "ada", {}, datetime.now(timezone.utc), "VPS", "abcdef01")
        added, rejected = run(listener._staff_append_rows([row]))
        self.assertEqual((added, rejected), (1, 0))
        self.assertEqual(self.me(cookie).status_code, 401)

    def test_the_open_page_signs_itself_out_on_a_401_and_not_on_a_403_or_404(self):
        html = access.panel_page(admin_name="Ada")
        self.assertIn('if (reply.status === 401) { location.replace(HOME_URL)', html)               # a 401 ends the visit and the page returns to the dashboard (his request, 2026-11-18)
        self.assertIn('api("/control/panel/me"', html)
        self.assertNotIn('api("/control/panel/state"', html)


class DocumentedBehaviourTests(unittest.TestCase):
    pass  # a test that needs an unpublished document was removed
if __name__ == "__main__":
    unittest.main(verbosity=1)
