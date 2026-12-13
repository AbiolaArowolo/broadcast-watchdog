# File:         test_encoder_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES encoders.py: who may restart an encoder (the signed-in super user only, never staff, an office PC or a stranger), what a request
#               can and cannot say, the relay from the standby to Core, Core's key endpoints, the audit log, the e-mail, the separate rate limit and what the public dashboard never sees.
# Inputs:       None (a throwaway database, fake mail, a fake link to the encoders, a fake other node, made-up requests). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded with the same FastAPI stand-in as ops/test_listener_units.py), ops/test_control_wiring.py, ops/test_staff_wiring.py (helpers only)
#               and ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_wiring.py

What is proven here, in plain words (the unpublished design notes): a browser may restart an encoder in exactly one way, as the signed-in SUPER USER, from Core's address (Core restarts
directly) or the standby's (the standby relays). A staff session, an office PC on the staff door and a stranger get "not found". Core's own key endpoints answer only the internal key.
A request can name only one of the four encoders and must say confirm: true; it can never carry an address, a command, an operator or a way in. Every restart that reached an encoder is
logged with who and how and mailed to the super user, a busy or not-set-up answer touches nothing, and a broken log or mail server never changes the answer.
"""
import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_control_wiring as tcw  # noqa: E402
import test_staff_wiring as tsw  # noqa: E402

listener, access, control, encoders = tcw.listener, tcw.access, tcw.control, fx.encoders
KEY, WHO, run, FakeRequest = tcw.KEY, tcw.WHO, tcw.run, tcw.FakeRequest
DOOR, MAIN_DOOR = tsw.DOOR, tsw.MAIN_DOOR
through = tsw.through
FIXED = ("ENCODER_RESTARTER", "_encoder_rate", "STAFF_DOOR_PORT", "SUPER_USER", "_peer_request", "IS_STANDBY", "NODE", "send_plain_mail", "ENCODER_MAIL_WAIT_SECONDS")


def request(payload=None, cookie=None, key=None, host="203.0.113.5", same_site=True, door=MAIN_DOOR, raw=None):
    headers = {"content-type": "application/json"}
    if same_site:
        headers["sec-fetch-site"] = "same-origin"
    if cookie:
        headers["cookie"] = cookie
    if key:
        headers["x-watchdog-control"] = key
    body = raw if raw is not None else (b"" if payload is None else json.dumps(payload).encode())
    return through(FakeRequest(headers, body, host=host), door)


class Base(tcw.Wiring):
    """A listener with a fake link to the encoders attached, and a way to look at what is in the log."""

    def setUp(self):
        super().setUp()
        self.saved_encoders = {name: getattr(listener, name) for name in FIXED}
        listener.STAFF_DOOR_PORT, listener.SUPER_USER = DOOR, WHO
        self.link = fx.FakeLink()
        self.clock = {"now": 1000.0}
        listener.ENCODER_RESTARTER = encoders.Restarter(self.link, encoders.Settings("admin", "not-a-real-password"), monotonic=lambda: self.clock["now"])
        listener._encoder_rate = listener.VisitorRate(60)
        listener._control_rate._seen.clear()
        self.peer_calls = []

    def tearDown(self):
        for name, value in self.saved_encoders.items():
            setattr(listener, name, value)
        super().tearDown()

    def super_cookie(self):
        return f"{listener.CONTROL_COOKIE}={access.issue_session(KEY, datetime.now(timezone.utc), 3600, listener._session_generation())}"

    def log_rows(self):
        with listener.db() as conn:
            return encoders.recent(conn, 50)

    def make_standby(self, peer):
        """This listener is now the standby on the VPS: no encoders of its own, and `peer` stands in for Core."""
        listener.IS_STANDBY, listener.NODE, listener.ENCODER_RESTARTER = True, control.VPS, None

        def fake_peer(method, path, payload=None, timeout=10):
            self.peer_calls.append((method, path, payload, timeout))
            return peer(method, path, payload)
        listener._peer_request = fake_peer

    def key_restart(self, payload, **kwargs):
        return run(listener.encoder_restart(request(payload, key=KEY, **kwargs)))


GOOD = {"encoder": "usa_backup", "confirm": True}


class CoreEndpointTests(Base):
    """The endpoints that touch the encoders. They answer only the internal key."""

    def test_the_status_answers_the_key_and_nothing_else(self):
        for label, kwargs in (("no credential", {}), ("wrong key", {"key": "x" * 40}), ("a super user's browser cookie alone", {"cookie": self.super_cookie()})):
            with self.subTest(label):
                self.assertEqual(run(listener.encoder_status(request(**kwargs))).status_code, 401)
        self.assertEqual(self.link.probes, [])

    def test_the_status_with_the_key_lists_the_four_encoders_without_any_login(self):
        reply = run(listener.encoder_status(request(key=KEY)))
        self.assertEqual(reply.status_code, 200)
        self.assertEqual([item["key"] for item in reply.content["encoders"]], ["site_c", "usa_roku", "caribbean_roku", "usa_backup"])
        self.assertTrue(all(item["last"] is None for item in reply.content["encoders"]))
        self.assertNotIn("not-a-real-password", json.dumps(reply.content))

    def test_a_node_without_encoders_answers_a_stranger_exactly_like_a_node_with_them(self):
        listener.ENCODER_RESTARTER = None
        for label, kwargs, expected in (("with the key", {"key": KEY}, 404), ("without", {}, 401), ("with a cookie", {"cookie": self.super_cookie()}, 401)):
            with self.subTest(label):
                self.assertEqual(run(listener.encoder_status(request(**kwargs))).status_code, expected)
                self.assertEqual(run(listener.encoder_restart(request(GOOD, **kwargs))).status_code, expected)

    def test_with_the_control_phase_off_the_encoder_door_does_not_exist(self):
        listener.CONTROL_KEY = ""
        self.assertEqual(run(listener.encoder_status(request(key=KEY))).status_code, 404)
        self.assertEqual(self.key_restart(GOOD).status_code, 404)

    def test_a_restart_with_the_key_goes_to_that_encoder_and_is_logged_with_who_and_how(self):
        reply = self.key_restart({**GOOD, "operator": "owner@example.test", "via": "standby-site"}, same_site=False)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual((reply.content["ok"], reply.content["state"], reply.content["encoder"]), (True, "done", "usa_backup"))
        self.assertEqual(self.link.restarts, [("192.168.7.169", "admin", "not-a-real-password")])
        rows = self.log_rows()
        self.assertEqual((len(rows), rows[0]["operator"], rows[0]["encoder"], rows[0]["result"], rows[0]["via"]), (1, "owner@example.test", "usa_backup", "done", "standby-site"))
        self.assertIn("203.0.113.5", rows[0]["detail"]["from"])                               # what the server itself saw, whatever the caller claimed
        self.assertNotIn("not-a-real-password", json.dumps(rows))

    def test_the_answer_carries_a_fresh_status_with_the_cooldown_and_the_last_restart(self):
        reply = self.key_restart(GOOD)
        item = [entry for entry in reply.content["status"]["encoders"] if entry["key"] == "usa_backup"][0]
        self.assertEqual(item["cooldown_s"], 180)
        self.assertEqual(item["last"]["operator"], "control key")
        self.assertEqual(item["last"]["result"], "done")

    def test_every_restart_that_reached_an_encoder_mails_the_super_user(self):
        self.key_restart(GOOD)
        self.assertEqual(len(tcw.FakeSmtp.sent), 1)
        recipients, text = tcw.FakeSmtp.sent[0]
        self.assertEqual(recipients, ["super@x.test"])
        for needle in ("Encoder restart DONE: USA backup", "192.168.7.169", "accepted the restart"):
            self.assertIn(needle, text)
        self.assertNotIn("not-a-real-password", text)

    def test_a_failure_to_reach_an_encoder_is_logged_and_mailed_too(self):
        self.link.result = encoders.LinkResult("unreachable")
        reply = self.key_restart(GOOD)
        self.assertEqual((reply.status_code, reply.content["state"], reply.content["ok"]), (200, "unreachable", False))
        self.assertEqual([row["result"] for row in self.log_rows()], ["unreachable"])
        self.assertIn("UNREACHABLE", tcw.FakeSmtp.sent[0][1])

    def test_a_request_can_only_name_one_of_the_four_and_must_confirm(self):
        bad = ({}, {"encoder": "usa_backup"}, {"encoder": "usa_backup", "confirm": False}, {"encoder": "usa_backup", "confirm": "true"}, {"encoder": "usa_backup", "confirm": 1},
               {"encoder": "192.168.7.50", "confirm": True}, {"encoder": "", "confirm": True}, {"encoder": ["usa_backup"], "confirm": True}, {"encoder": "USA_BACKUP", "confirm": True},
               {**GOOD, "ip": "192.168.7.50"}, {**GOOD, "command": "reboot"}, {**GOOD, "path": "/reboot"}, {**GOOD, "user": "admin"})
        for payload in bad:
            with self.subTest(payload=payload):
                self.assertEqual(self.key_restart(payload).status_code, 400)
        self.assertEqual(self.link.restarts, [])
        self.assertEqual(self.log_rows(), [])
        self.assertEqual(tcw.FakeSmtp.sent, [])

    def test_the_operator_must_be_a_short_line(self):
        for operator in ("", "   ", "x" * 81, 5, None):
            self.assertEqual(self.key_restart({**GOOD, "operator": operator}).status_code, 400, repr(operator))
        self.assertEqual(self.link.restarts, [])

    def test_a_second_press_inside_the_cooldown_is_refused_and_touches_nothing(self):
        self.key_restart(GOOD)
        again = self.key_restart(GOOD)
        self.assertEqual((again.status_code, again.content["state"]), (409, "busy"))
        self.assertEqual(len(self.link.restarts), 1)
        self.assertEqual(len(self.log_rows()), 1)                                             # a refused press is not an event on the encoder
        self.assertEqual(len(tcw.FakeSmtp.sent), 1)

    def test_a_broken_log_or_a_down_mail_server_never_changes_the_answer(self):
        original = encoders.insert_log

        def broken(*args, **kwargs):
            raise RuntimeError("database is locked")
        encoders.insert_log = broken
        try:
            tcw.FakeSmtp.down = True
            reply = self.key_restart(GOOD)
        finally:
            encoders.insert_log = original
        self.assertEqual((reply.status_code, reply.content["state"]), (200, "done"))
        self.assertEqual(len(self.link.restarts), 1)

    def test_a_slow_mail_server_does_not_hold_the_answer_back(self):
        sent = []
        listener.ENCODER_MAIL_WAIT_SECONDS = 0.2
        listener.send_plain_mail = lambda subject, body, to: (time.sleep(1.5), sent.append(subject))

        async def timed():                                                # measured inside the loop: asyncio.run itself waits for the mail thread when it shuts down
            began = time.monotonic()
            return await listener.encoder_restart(request(GOOD, key=KEY)), time.monotonic() - began
        reply, took = run(timed())
        self.assertEqual(reply.status_code, 200)
        self.assertLess(took, 1.0)
        for _ in range(60):
            if sent:
                break
            time.sleep(0.05)
        self.assertEqual(len(sent), 1)                                    # the mail still goes out in its own thread

    def test_the_status_never_shows_a_last_restart_that_only_failed(self):
        self.link.result = encoders.LinkResult("refused_login", 401)
        self.key_restart(GOOD)
        item = [entry for entry in run(listener.encoder_status(request(key=KEY))).content["encoders"] if entry["key"] == "usa_backup"][0]
        self.assertIsNone(item["last"])

    def test_a_locked_log_never_takes_the_status_down(self):
        original = encoders.last_by_encoder
        encoders.last_by_encoder = lambda conn: (_ for _ in ()).throw(RuntimeError("database is locked"))
        try:
            reply = run(listener.encoder_status(request(key=KEY)))
        finally:
            encoders.last_by_encoder = original
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(len(reply.content["encoders"]), 4)

    def test_it_has_its_own_rate_limit_apart_from_the_panels_buttons_and_the_matrix(self):
        listener._encoder_rate = listener.VisitorRate(3)
        codes = [run(listener.encoder_status(request(key=KEY))).status_code for _ in range(5)]
        self.assertEqual(codes, [200, 200, 200, 429, 429])


class CoreBrowserTests(Base):
    """The browser endpoints on Core itself: the signed-in super user, and nobody else."""

    def get(self, **kwargs):
        return run(listener.encoder_panel_status(request(**kwargs)))

    def post(self, payload, **kwargs):
        return run(listener.encoder_panel_restart(request(payload, **kwargs)))

    def test_nobody_but_the_super_user_gets_anything_not_even_a_hint(self):
        for label, kwargs in (("a stranger", {}), ("a wrong key", {"key": "x" * 40}), ("a wrong cookie", {"cookie": f"{listener.CONTROL_COOKIE}=garbage"}),
                              ("an office pc on the staff door", {"door": DOOR}), ("the staff door with a made-up pass", {"door": DOOR, "cookie": "x=y"})):
            with self.subTest(label):
                self.assertEqual(self.get(**kwargs).status_code, 404)
                self.assertEqual(self.post(GOOD, **kwargs).status_code, 404)
        self.assertEqual((self.link.probes, self.link.restarts), ([], []))

    def test_the_control_key_is_the_super_users_own_pc_tool_and_needs_no_same_site_proof(self):
        self.assertEqual(self.post(GOOD, key=KEY, same_site=False).status_code, 200)
        self.assertEqual(self.link.restarts, [("192.168.7.169", "admin", "not-a-real-password")])
        self.assertEqual(self.log_rows()[0]["via"], "core-site")                              # the way in is decided here, never claimed

    def test_the_super_user_sees_the_encoders_and_restarts_one_as_himself(self):
        status = self.get(cookie=self.super_cookie())
        self.assertEqual((status.status_code, status.content["core_reached"], len(status.content["encoders"])), (200, True, 4))
        reply = self.post(GOOD, cookie=self.super_cookie())
        self.assertEqual((reply.status_code, reply.content["state"]), (200, "done"))
        row = self.log_rows()[0]
        self.assertEqual((row["operator"], row["via"], row["encoder"]), (WHO, "core-site", "usa_backup"))

    def test_a_press_must_come_from_the_page_itself(self):
        self.assertEqual(self.post(GOOD, cookie=self.super_cookie(), same_site=False).status_code, 403)
        self.assertEqual(self.link.restarts, [])

    def test_the_browser_cannot_choose_the_operator_the_way_in_an_address_or_a_command(self):
        for payload in ({**GOOD, "operator": "someone else"}, {**GOOD, "via": "control-key"}, {**GOOD, "ip": "192.168.7.1"}, {**GOOD, "command": "x"}, {"encoder": "usa_backup"},
                        {"encoder": "usa_backup", "confirm": False}, {"encoder": "nope", "confirm": True}, {}):
            with self.subTest(payload=payload):
                self.assertEqual(self.post(payload, cookie=self.super_cookie()).status_code, 400)
        self.assertEqual(self.link.restarts, [])

    def test_a_body_that_is_not_json_is_refused(self):
        self.assertEqual(self.post(None, cookie=self.super_cookie(), raw=b"not json").status_code, 400)
        self.assertEqual(self.link.restarts, [])

    def test_it_has_its_own_rate_limit(self):
        listener._encoder_rate = listener.VisitorRate(3)
        self.assertEqual([self.get(cookie=self.super_cookie()).status_code for _ in range(5)], [200, 200, 200, 429, 429])


class RealStaffSessionTests(tsw.StaffWiring):
    """A staff member who really signed in (through the staff suite's own sign-in) is still not the super user: the encoder doors stay shut to them, on the staff door and off it."""

    def setUp(self):
        super().setUp()
        self.saved_encoders = {name: getattr(listener, name) for name in ("ENCODER_RESTARTER", "_encoder_rate")}
        self.link = fx.FakeLink()
        listener.ENCODER_RESTARTER = encoders.Restarter(self.link, encoders.Settings("admin", "not-a-real-password"))
        listener._encoder_rate = listener.VisitorRate(60)

    def tearDown(self):
        for name, value in self.saved_encoders.items():
            setattr(listener, name, value)
        super().tearDown()

    def test_a_signed_in_staff_member_gets_nothing_from_any_encoder_door(self):
        self.add("ada")
        cookie = self.staff_cookie("ada")
        self.assertEqual(run(listener._staff_caller(request(cookie=cookie, door=DOOR))), "ada")        # the cookie really is a valid staff session
        for door in (DOOR, MAIN_DOOR):
            with self.subTest(door=door):
                self.assertEqual(run(listener.encoder_panel_status(request(cookie=cookie, door=door))).status_code, 404)
                self.assertEqual(run(listener.encoder_panel_restart(request(GOOD, cookie=cookie, door=door))).status_code, 404)
                self.assertEqual(run(listener.encoder_status(request(cookie=cookie, door=door))).status_code, 401)
                self.assertEqual(run(listener.encoder_restart(request(GOOD, cookie=cookie, door=door))).status_code, 401)
        self.assertEqual((self.link.probes, self.link.restarts), ([], []))


class StandbyBrowserTests(Base):
    """The browser endpoints on the standby, which relay to Core. Only the super user."""

    CORE_STATUS = {"configured": True, "busy": False, "checked_at": "2026-11-16T10:00:00+00:00", "encoders": [{"key": "site_c", "name": "Site C encoder", "online": True, "cooldown_s": 0, "last": None}]}

    def setUp(self):
        super().setUp()
        self.make_standby(lambda method, path, payload: (200, dict(self.CORE_STATUS)) if method == "GET" else (200, {"ok": True, "state": "done", "message": "USA backup accepted the restart."}))

    def get(self, **kwargs):
        return run(listener.encoder_panel_status(request(**kwargs)))

    def post(self, payload, **kwargs):
        return run(listener.encoder_panel_restart(request(payload, **kwargs)))

    def test_only_the_super_user_is_relayed_on_any_address_of_the_standby(self):
        for door in (DOOR, MAIN_DOOR, None):
            with self.subTest(door=door):
                self.peer_calls.clear()
                self.assertEqual(self.get(cookie=self.super_cookie(), door=door).status_code, 200)
                self.assertEqual(self.post(GOOD, cookie=self.super_cookie(), door=door).status_code, 200)
                self.assertEqual(self.peer_calls[-1][2], {"encoder": "usa_backup", "confirm": True, "operator": WHO, "via": "standby-site"})

    def test_an_office_pc_on_the_staff_door_is_not_enough(self):
        self.assertEqual(self.get(door=DOOR).status_code, 404)
        self.assertEqual(self.post(GOOD, door=DOOR).status_code, 404)
        self.assertEqual(self.peer_calls, [])

    def test_the_status_is_cores_and_a_forced_refresh_asks_core_to_read_again(self):
        reply = self.get(cookie=self.super_cookie())
        self.assertEqual((reply.content["core_reached"], reply.content["encoders"][0]["key"]), (True, "site_c"))
        self.assertEqual(self.peer_calls[0][:2], ("GET", "/control/encoders"))
        req = request(cookie=self.super_cookie())
        req.query_params = {"fresh": "1"}
        run(listener.encoder_panel_status(req))
        self.assertEqual(self.peer_calls[1][1], "/control/encoders?fresh=1")

    def test_a_press_is_relayed_with_a_long_enough_wait_and_the_standby_touches_no_encoder(self):
        reply = self.post(GOOD, cookie=self.super_cookie())
        self.assertEqual((reply.status_code, reply.content["state"]), (200, "done"))
        method, path, _payload, timeout = self.peer_calls[0]
        self.assertEqual((method, path), ("POST", "/control/encoders/restart"))
        self.assertGreaterEqual(timeout, 20)
        self.assertEqual((self.link.probes, self.link.restarts), ([], []))

    def test_the_confirmation_and_the_name_are_checked_here_before_core_is_asked(self):
        for payload in ({"encoder": "usa_backup"}, {"encoder": "usa_backup", "confirm": "true"}, {"encoder": "x", "confirm": True}, {**GOOD, "operator": "me"}):
            self.assertEqual(self.post(payload, cookie=self.super_cookie()).status_code, 400)
        self.assertEqual(self.peer_calls, [])

    def test_when_core_cannot_be_reached_nothing_is_assumed(self):
        self.make_standby(lambda method, path, payload: (None, {}))
        status = self.get(cookie=self.super_cookie())
        self.assertEqual((status.status_code, status.content["core_reached"], status.content["encoders"]), (200, False, []))
        press = self.post(GOOD, cookie=self.super_cookie())
        self.assertEqual((press.status_code, press.content["ok"], press.content["state"]), (200, False, "core_unreachable"))
        self.assertIn("may or may not have been restarted", press.content["message"])         # the request may have gone out before the answer was lost

    def test_cores_busy_answer_passes_through_a_refusal_is_explained_and_no_set_up_hides_the_card(self):
        self.make_standby(lambda method, path, payload: (409, {"ok": False, "state": "busy", "message": "Another encoder restart is being sent."}))
        busy = self.post(GOOD, cookie=self.super_cookie())
        self.assertEqual((busy.status_code, busy.content["state"]), (409, "busy"))
        self.make_standby(lambda method, path, payload: (401, {}))
        refused = self.post(GOOD, cookie=self.super_cookie())
        self.assertEqual((refused.status_code, refused.content["state"]), (200, "core_refused"))
        self.make_standby(lambda method, path, payload: (404, {}))
        self.assertEqual(self.get(cookie=self.super_cookie()).status_code, 404)

    def test_the_standby_has_the_same_separate_rate_limit(self):
        listener._encoder_rate = listener.VisitorRate(3)
        self.assertEqual([self.get(cookie=self.super_cookie()).status_code for _ in range(5)], [200, 200, 200, 429, 429])


class NothingPublicTests(Base):
    def test_the_public_dashboard_data_never_mentions_an_encoder_restart(self):
        self.key_restart(GOOD)
        with listener.db() as conn:
            events = [tuple(row) for row in conn.execute("SELECT * FROM events").fetchall()]
        self.assertNotIn("encoder", json.dumps(events).lower().replace("encoder_", "x"))      # the audit lives in its own table, not the events the dashboard shows

    def test_with_no_login_set_the_setting_is_off_and_nothing_is_created(self):
        restarter, problems = (None, []) if not encoders.settings_from_environ({})[0] else (1, [])
        self.assertEqual((restarter, problems), (None, []))


if __name__ == "__main__":
    unittest.main(verbosity=1)
